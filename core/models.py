import os
import re
import struct
import zlib

import PIL.Image

from io import BytesIO

from django.conf import settings
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.db import models, transaction
from django.dispatch import receiver

from core.fetch import fetch_image
from django_images.models import Image as BaseImage, Thumbnail
from taggit.managers import TaggableManager

from users.models import User


class ImageManager(models.Manager):
    # Extension used to store each image format, keyed by the name Pillow
    # reports in Image.format. The stored extension must be derived from the
    # decoded content, never from the URL: a file that is a valid image *and*
    # valid HTML (a polyglot) hosted at a ".html" URL would otherwise be saved
    # as ".html" and served by nginx as text/html, giving stored XSS.
    _FORMAT_EXTENSION = {
        'JPEG': '.jpg',
        'PNG': '.png',
        'GIF': '.gif',
        'WEBP': '.webp',
        'BMP': '.bmp',
        'TIFF': '.tiff',
        'ICO': '.ico',
    }

    _INVALID_IMAGE_ERRORS = (
        PIL.UnidentifiedImageError,
        PIL.Image.DecompressionBombError,
        OSError,
        SyntaxError,
        ValueError,
        TypeError,
        EOFError,
        IndexError,
        struct.error,
        zlib.error,
    )

    @classmethod
    def _detect_image_extension(cls, fp):
        """Validate decoded image bytes and return a safe '.ext', or None."""
        fp.seek(0)
        try:
            with PIL.Image.open(fp) as img:
                image_format = img.format
                width, height = img.size
                if not image_format or not width or not height \
                        or width <= 0 or height <= 0:
                    return None
                img.verify()
            fp.seek(0)
            with PIL.Image.open(fp) as img:
                img.load()
        except cls._INVALID_IMAGE_ERRORS:
            return None
        finally:
            fp.seek(0)
        ext = cls._FORMAT_EXTENSION.get(image_format)
        if ext is None:
            extensions = sorted(
                e for e, fmt in PIL.Image.registered_extensions().items()
                if fmt == image_format
            )
            ext = extensions[0] if extensions else '.' + image_format.lower()
        # The format name comes from Pillow, not from user input, but keep a
        # hard guard so only a plain alphanumeric suffix can ever be stored.
        if not re.fullmatch(r'\.[a-z0-9]+', ext):
            return None
        return ext

    # FIXME: Move this into an asynchronous task
    def create_for_url(self, url, referer=None, owner=None):
        file_name = url.split("/")[-1].split('#')[0].split('?')[0]
        # Raises core.fetch.ImageFetchError if the URL cannot be fetched
        data = fetch_image(url, referer)
        if not data:
            return None
        buf = BytesIO(data)
        ext = self._detect_image_extension(buf)
        if ext is None:
            return None
        # Replace any extension taken from the URL with one that matches the
        # decoded image format (see _FORMAT_EXTENSION above).
        base = os.path.splitext(file_name)[0] or 'image'
        file_name = base + ext
        buf.seek(0)
        obj = InMemoryUploadedFile(buf, 'image', file_name,
                                   None, len(data), None)
        # create the image and its thumbnails in one transaction, removing
        # a chance of getting Database into a inconsistent state when we
        # try to create thumbnails one by one later
        try:
            with transaction.atomic():
                image = self.create(image=obj, owner=owner)
                try:
                    Thumbnail.objects.get_or_create_at_sizes(
                        image, settings.IMAGE_SIZES.keys()
                    )
                except Exception:
                    if image.image and image.image.name:
                        image.image.delete(save=False)
                    raise
        except (KeyError,) + self._INVALID_IMAGE_ERRORS:
            return None
        return image


class Image(BaseImage):
    objects = ImageManager()

    class Sizes:
        standard = "standard"
        thumbnail = "thumbnail"
        square = "square"

    class Meta:
        proxy = True

    @property
    def standard(self):
        return Thumbnail.objects.get(
            original=self, size=self.Sizes.standard
        )

    @property
    def thumbnail(self):
        return Thumbnail.objects.get(
            original=self, size=self.Sizes.thumbnail
        )

    @property
    def square(self):
        return Thumbnail.objects.get(
            original=self, size=self.Sizes.square
        )


class Board(models.Model):
    class Meta:
        # unique_together already creates an index on these columns, so the
        # former redundant index_together (removed in Django 5.1) is dropped.
        unique_together = ("submitter", "name")

    submitter = models.ForeignKey(User, on_delete=models.CASCADE)
    name = models.CharField(max_length=128, blank=False, null=False)
    private = models.BooleanField(default=False, blank=False)
    pins = models.ManyToManyField("Pin", related_name="pins", blank=True)

    published = models.DateTimeField(auto_now_add=True)


class Pin(models.Model):
    submitter = models.ForeignKey(User, on_delete=models.CASCADE)
    private = models.BooleanField(default=False, blank=False)
    url = models.CharField(null=True, blank=True, max_length=2048)
    referer = models.CharField(null=True, blank=True, max_length=2048)
    description = models.TextField(blank=True, null=True)
    image = models.ForeignKey(Image, related_name='pin', on_delete=models.CASCADE)
    published = models.DateTimeField(auto_now_add=True)
    tags = TaggableManager()

    def tag_list(self):
        return self.tags.all()

    def __unicode__(self):
        return '%s - %s' % (self.submitter, self.published)


def user_may_pin_image(user, image):
    """Whether ``user`` may attach the existing ``image`` to a new pin."""
    if image.owner_id is not None:
        return image.owner_id == user.pk
    # Image stored before ownership was recorded: accept it only when it
    # already has pins and all of them are the user's, so nobody can take
    # over another user's (possibly private) image by its sequential ID.
    pins = Pin.objects.filter(image_id=image.pk)
    return pins.exists() and not pins.exclude(submitter=user).exists()


@receiver(models.signals.post_delete, sender=Pin)
def delete_pin_images(sender, instance, **kwargs):
    # Several pins may share one image, and Pin.image cascades: deleting
    # the image while another pin uses it would delete that pin too.
    # Lock the image row (pin creation takes the same lock) so a pin
    # added concurrently is either seen here or refused there.
    with transaction.atomic():
        image = Image.objects.select_for_update().filter(
            pk=instance.image_id,
        ).first()
        if image is None:
            return
        if Pin.objects.filter(image_id=image.pk).exists():
            return
        image.delete()
