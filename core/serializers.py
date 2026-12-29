import logging
import re

from urllib.parse import urlparse

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from taggit.models import Tag

from core.fetch import ImageFetchError
from core.models import Image, Board
from core.models import Pin, user_may_pin_image
from django_images.models import Thumbnail
from users.serializers import UserSerializer
from users.models import User


logger = logging.getLogger(__name__)


def filter_private_pin(request, query):
    if request.user.is_authenticated:
        query = query.exclude(~Q(submitter=request.user), private=True)
    else:
        query = query.exclude(private=True)
    return query.select_related('image', 'submitter')


def filter_private_board(request, query):
    if request.user.is_authenticated:
        query = query.exclude(~Q(submitter=request.user), private=True)
    else:
        query = query.exclude(private=True)
    return query


class ThumbnailSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Thumbnail
        fields = (
            "image",
            "width",
            "height",
        )


class ImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Image
        fields = (
            "id",
            "image",
            "width",
            "height",
            "standard",
            "thumbnail",
            "square",
        )
        extra_kwargs = {
            "width": {"read_only": True},
            "height": {"read_only": True},
        }

    standard = ThumbnailSerializer(read_only=True)
    thumbnail = ThumbnailSerializer(read_only=True)
    square = ThumbnailSerializer(read_only=True)

    def validate_image(self, value):
        if Image.objects._detect_image_extension(value) is None:
            raise ValidationError(
                "Upload a valid image. The file you uploaded was either "
                "not an image or a corrupted image."
            )
        return value

    def create(self, validated_data):
        with transaction.atomic():
            image = super(ImageSerializer, self).create(validated_data)
            try:
                Thumbnail.objects.get_or_create_at_sizes(
                    image, settings.IMAGE_SIZES.keys()
                )
            except Exception:
                if image.image and image.image.name:
                    image.image.delete(save=False)
                raise
        return image


class TagSerializer(serializers.SlugRelatedField):
    class Meta:
        model = Tag
        fields = ("name",)

    queryset = Tag.objects.all()

    def __init__(self, **kwargs):
        super(TagSerializer, self).__init__(
            slug_field="name",
            **kwargs
        )

    def to_internal_value(self, data):
        obj, _ = self.get_queryset().get_or_create(
            defaults={self.slug_field: data, "slug": data},
            **{self.slug_field: data}
        )
        return obj


class PinSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Pin
        fields = (
            settings.DRF_URL_FIELD_NAME,
            "private",
            "id",
            "submitter",
            "url",
            "description",
            "referer",
            "image",
            "image_by_id",
            "tags",
        )

    submitter = UserSerializer(read_only=True)
    tags = TagSerializer(
        many=True,
        source="tag_list",
        required=False,
    )
    image = ImageSerializer(required=False, read_only=True)
    image_by_id = serializers.PrimaryKeyRelatedField(
        queryset=Image.objects.all(),
        write_only=True,
        required=False,
    )

    @staticmethod
    def _reject_script_url(value):
        # url and referer are rendered as link hrefs in the SPA, so a
        # "javascript:" (or other non-web) scheme would be a stored XSS.
        # Browsers ignore ASCII whitespace and control characters inside a
        # URL, so strip them before reading the scheme.
        if not value:
            return value
        cleaned = re.sub(r'[\x00-\x20]', '', value)
        scheme = urlparse(cleaned).scheme.lower()
        if scheme and scheme not in ('http', 'https'):
            raise ValidationError("Only http and https links are allowed.")
        return value

    def validate_url(self, value):
        return self._reject_script_url(value)

    def validate_referer(self, value):
        return self._reject_script_url(value)

    def create(self, validated_data):
        image_by_id = validated_data.pop("image_by_id", None)
        if not validated_data.get('url') and image_by_id is None:
            raise ValidationError(
                detail={
                    "url-or-image": "Either url or image_by_id is required."
                },
            )

        submitter = self.context['request'].user
        if validated_data.get('url'):
            url = validated_data['url']
            try:
                image = Image.objects.create_for_url(
                    url,
                    validated_data.get('referer', url),
                    owner=submitter,
                )
            except ImageFetchError as e:
                logger.warning(
                    "Cannot fetch image for a pin from %r: %s. If it is on "
                    "your own network, add that network to "
                    "IMAGE_FETCH_ALLOWED_NETWORKS.", url, e,
                )
                # One message for blocked and failed fetches, so the
                # response does not tell what is on the server's network.
                raise ValidationError(
                    {"url": "Cannot fetch image from this URL."}
                )
            if not image:
                raise ValidationError({"url": "invalid image content"})
            return self._create_pin(submitter, image, validated_data)
        # Hold the image row lock until the pin exists, so a concurrent
        # delete of the image's last pin cannot remove it under us
        # (see core.models.delete_pin_images).
        with transaction.atomic():
            image = Image.objects.select_for_update().filter(
                pk=image_by_id.pk,
            ).first()
            if image is None or not user_may_pin_image(submitter, image):
                # Same message as for a missing ID: do not reveal whether
                # another user's image exists.
                field = self.fields['image_by_id']
                raise ValidationError({
                    "image_by_id": [
                        field.error_messages['does_not_exist'].format(
                            pk_value=image_by_id.pk,
                        ),
                    ],
                })
            return self._create_pin(submitter, image, validated_data)

    @staticmethod
    def _create_pin(submitter, image, validated_data):
        tags = validated_data.pop('tag_list', [])
        pin = Pin.objects.create(submitter=submitter, image=image, **validated_data)
        if tags:
            pin.tags.set(tags)
        return pin

    def update(self, instance, validated_data):
        tags = validated_data.pop('tag_list', None)
        if tags:
            instance.tags.set(tags)
        else:
            instance.tags.set([])
        # change for image-id or image is not allowed
        validated_data.pop('image_by_id', None)
        return super(PinSerializer, self).update(instance, validated_data)


class PinIdListField(serializers.ListField):
    child = serializers.IntegerField(
        min_value=1
    )


class BoardAutoCompleteSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Board
        fields = (
            settings.DRF_URL_FIELD_NAME,
            'id',
            'name',
        )


class BoardSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Board
        fields = (
            settings.DRF_URL_FIELD_NAME,
            "id",
            "name",
            "private",
            "total_pins",
            "cover",
            "published",
            "submitter",
            "pins_to_add",
            "pins_to_remove",
        )
        read_only_fields = ('submitter', 'published')
        extra_kwargs = {
            'submitter': {"view_name": "users:user-detail"},
        }

    submitter = UserSerializer(read_only=True)
    total_pins = serializers.SerializerMethodField(
        read_only=True,
    )
    cover = serializers.SerializerMethodField(
        read_only=True,
    )
    pins_to_add = PinIdListField(
        max_length=10,
        write_only=True,
        required=False,
        allow_empty=False,
        help_text="only patch method works for this field",
    )
    pins_to_remove = PinIdListField(
        max_length=10,
        write_only=True,
        required=False,
        allow_empty=False,
        help_text="only patch method works for this field"
    )

    def get_total_pins(self, instance) -> int:
        query = instance.pins.all()
        request = self.context['request']
        query = filter_private_pin(request, query)
        return query.count()

    def get_cover(self, instance: Board) -> dict or None:
        # A board may hold pins of other users that became private after
        # being added, so filter like get_total_pins() does.
        request = self.context['request']
        pin = filter_private_pin(request, instance.pins.all()).first()
        if pin is None:
            return None
        return PinSerializer(pin, context=self.context).data

    @staticmethod
    def _get_list(pins_id, submitter: User):
        pins = Pin.objects.filter(id__in=pins_id)
        valid_pins = []
        for pin in pins:
            if pin.private and pin.submitter != submitter:
                continue
            valid_pins.append(pin)
        return valid_pins

    def update(self, instance: Board, validated_data):
        pins_to_add = validated_data.pop("pins_to_add", [])
        pins_to_remove = validated_data.pop("pins_to_remove", [])
        board = Board.objects.filter(
            submitter=instance.submitter,
            name=validated_data.get('name', None)
        ).first()
        if board and board.id != instance.id:
            raise ValidationError(
                detail={'name': "Board with this name already exists"}
            )
        instance = super(BoardSerializer, self).update(instance, validated_data)
        changed = False
        if pins_to_add:
            changed = True
            for pin in self._get_list(pins_to_add, instance.submitter):
                instance.pins.add(pin)
        if pins_to_remove:
            changed = True
            # The owner may remove any pin on their board, including one
            # that became private after it was added.
            for pin in instance.pins.filter(id__in=pins_to_remove):
                instance.pins.remove(pin)
        if changed:
            instance.save()
        return instance

    def create(self, validated_data):
        validated_data.pop('pins_to_remove', None)
        validated_data.pop('pins_to_add', None)
        user = self.context['request'].user
        if Board.objects.filter(name=validated_data['name'], submitter=user).exists():
            raise ValidationError(
                detail={"name": "board with this name already exists."}
            )
        validated_data['submitter'] = user
        return super(BoardSerializer, self).create(validated_data)


class TagAutoCompleteSerializer(serializers.ModelSerializer):

    class Meta:
        model = Tag
        fields = ('name', )
