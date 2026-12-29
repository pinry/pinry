from io import BytesIO
import json
import os
import shutil
import socket
import struct
import tempfile
import zlib

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
import mock
import PIL.Image
import requests
from rest_framework import status
from rest_framework.test import APITestCase
import urllib3

from taggit.models import Tag

from .helpers import TEST_IMAGE_PATH, create_image, create_user, create_pin
from core.fetch import ImageFetchError
from core.models import Pin, Image, Board
from django_images.models import Thumbnail


def _teardown_models():
    Pin.objects.all().delete()
    Image.objects.all().delete()
    Tag.objects.all().delete()
    Board.objects.all().delete()


def mock_fetch_image(url, referer=None):
    with open('docs/src/imgs/logo-dark.png', 'rb') as fp:
        return fp.read()


def mock_fetch_image_with_non_image_content(url, referer=None):
    return b"abcd"


def mock_fetch_image_failed(url, referer=None):
    raise ImageFetchError("connected to 127.0.0.1, which is not allowed")


class ImageTests(APITestCase):
    def test_post_create_unsupported(self):
        url = reverse("image-list")
        data = {}
        response = self.client.post(
            url,
            data=data,
            format='json',
        )
        self.assertEqual(response.status_code, 401, response.data)


class BoardPrivacyTests(APITestCase):

    def setUp(self):
        super(BoardPrivacyTests, self).setUp()
        self.owner = create_user("default")
        self.non_owner = create_user("non_owner")

        self.private_board = Board.objects.create(
            name="test_board",
            submitter=self.owner,
            private=True,
        )
        self.board_url = reverse("board-detail", kwargs={"pk": self.private_board.pk})
        self.boards_url = reverse("board-list")

    def tearDown(self):
        _teardown_models()

    def _create_pin_with_non_owner(self, private):
        image = create_image()
        pin = create_pin(self.non_owner, image=image, tags=[])
        pin.private = private
        pin.save()
        return pin

    def test_should_non_owner_and_anonymous_user_has_no_permission_to_list_private_board(self):
        resp = self.client.get(self.boards_url)
        self.assertEqual(resp.json()['results'], [], resp.content)

        self.client.login(username=self.non_owner.username, password='password')
        resp = self.client.get(self.boards_url)
        self.assertEqual(resp.json()['results'], [], resp.content)

    def test_should_non_owner_and_anonymous_user_not_auto_complete_private_board(self):
        url = reverse("board-auto-complete-list")
        resp = self.client.get(url)
        self.assertEqual(resp.json(), [], resp.content)

        self.client.login(username=self.non_owner.username, password='password')
        resp = self.client.get(url)
        self.assertEqual(resp.json(), [], resp.content)

    def test_should_owner_has_permission_to_list_private_board(self):
        self.client.login(username=self.owner.username, password='password')
        resp = self.client.get(self.boards_url)
        results = resp.json()['results']
        self.assertEqual([b['id'] for b in results], [self.private_board.id], resp.content)

        resp = self.client.get(reverse("board-auto-complete-list"))
        self.assertEqual([b['id'] for b in resp.json()], [self.private_board.id], resp.content)

    def test_should_non_owner_and_anonymous_user_has_no_permission_to_view_private_board(self):
        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 404)

        self.client.login(username=self.non_owner.username, password='password')
        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 404)

    def test_should_owner_has_permission_to_view_private_board(self):
        self.client.login(username=self.owner.username, password='password')
        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 200)

    def test_should_owner_has_no_permission_to_add_private_pin_of_other_user_to_board(self):
        self.client.login(username=self.owner.username, password='password')

        private_pin_of_other_user = self._create_pin_with_non_owner(True)

        resp = self.client.patch(self.board_url, data={"pins_to_add": [private_pin_of_other_user.id, ]})
        self.assertEqual(resp.status_code, 200)

        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['total_pins'], 0, resp.json())

    def test_should_owner_has_permission_to_add_non_private_pin_of_other_user_to_board(self):
        self.client.login(username=self.owner.username, password='password')

        private_pin_of_other_user = self._create_pin_with_non_owner(False)

        resp = self.client.patch(self.board_url, data={"pins_to_add": [private_pin_of_other_user.id, ]})
        self.assertEqual(resp.status_code, 200)

        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['total_pins'], 1, resp.json())

    def test_should_only_owner_list_pins_of_private_board(self):
        pin = create_pin(self.owner, image=create_image(), tags=[])
        self.private_board.pins.add(pin)
        url = "{}?pins__id={}".format(reverse("pin-list"), self.private_board.pk)

        resp = self.client.get(url)
        self.assertEqual(resp.json()['results'], [], resp.content)

        self.client.login(username=self.non_owner.username, password='password')
        resp = self.client.get(url)
        self.assertEqual(resp.json()['results'], [], resp.content)

        self.client.login(username=self.owner.username, password='password')
        resp = self.client.get(url)
        self.assertEqual([p['id'] for p in resp.json()['results']], [pin.id])


class PinPrivacyTests(APITestCase):

    def setUp(self):
        super(PinPrivacyTests, self).setUp()
        self.owner = create_user("default")
        self.non_owner = create_user("non_owner")

        with mock.patch('core.models.fetch_image', mock_fetch_image):
            image = create_image()
        self.private_pin = Pin.objects.create(
            submitter=self.owner,
            image=image,
            private=True,
        )
        self.private_pin_url = reverse("pin-detail", kwargs={"pk": self.private_pin.pk})

        self.board = Board.objects.create(name="test_board", submitter=self.owner)
        self.board.pins.add(self.private_pin)
        self.board.save()
        self.board_url = reverse("board-detail", kwargs={"pk": self.board.pk})

    def tearDown(self):
        _teardown_models()

    def test_should_non_owner_and_anonymous_user_has_no_permission_to_list_private_pin(self):
        resp = self.client.get(reverse("pin-list"))
        self.assertEqual(len(resp.json()['results']), 0, resp.content)

        self.client.login(username=self.non_owner.username, password='password')
        resp = self.client.get(reverse("pin-list"))
        self.assertEqual(len(resp.json()['results']), 0, resp.content)

    def test_should_owner_user_has_permission_to_list_private_pin(self):
        self.client.login(username=self.owner.username, password='password')
        resp = self.client.get(reverse("pin-list"))
        self.assertEqual(len(resp.json()['results']), 1, resp.content)

    def test_should_owner_has_permission_to_view_private_pin(self):
        self.client.login(username=self.owner.username, password='password')
        resp = self.client.get(self.private_pin_url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['id'], self.private_pin.id)

    def test_should_anonymous_user_has_no_permission_to_view_private_pin(self):
        resp = self.client.get(self.private_pin_url)
        self.assertEqual(resp.status_code, 404)

    def test_should_non_owner_has_no_permission_to_view_private_pin(self):
        self.client.login(username=self.non_owner.username, password='password')
        resp = self.client.get(self.private_pin_url)
        self.assertEqual(resp.status_code, 404)

    def test_should_anonymous_user_not_see_private_pin_as_board_cover(self):
        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()['cover'], resp.content)

        resp = self.client.get(reverse("board-list"))
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()['results'][0]['cover'], resp.content)

    def test_should_non_owner_not_see_private_pin_as_board_cover(self):
        self.client.login(username=self.non_owner.username, password='password')
        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()['cover'], resp.content)

    def test_should_owner_see_private_pin_as_board_cover(self):
        self.client.login(username=self.owner.username, password='password')
        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['cover']['id'], self.private_pin.id)

    def test_should_board_cover_skip_private_pin_for_other_users(self):
        public_pin = create_pin(self.owner, image=create_image(), tags=[])
        self.board.pins.add(public_pin)

        resp = self.client.get(self.board_url)
        self.assertEqual(resp.json()['cover']['id'], public_pin.id, resp.content)


class BoardCoverOfOtherUsersPinTests(APITestCase):
    """A public board shows another user's pin that later became private."""

    def setUp(self):
        super(BoardCoverOfOtherUsersPinTests, self).setUp()
        self.pin_owner = create_user("pin_owner")
        self.board_owner = create_user("board_owner")

        self.pin = create_pin(self.pin_owner, image=create_image(), tags=[])
        self.board = Board.objects.create(name="board", submitter=self.board_owner)
        self.board_url = reverse("board-detail", kwargs={"pk": self.board.pk})

        self.client.login(username=self.board_owner.username, password='password')
        resp = self.client.patch(self.board_url, data={"pins_to_add": [self.pin.id]})
        self.assertEqual(resp.status_code, 200)
        self.client.logout()

        self.pin.private = True
        self.pin.save()

    def tearDown(self):
        _teardown_models()

    def test_should_anonymous_user_not_see_pin_as_cover(self):
        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['total_pins'], 0, resp.content)
        self.assertIsNone(resp.json()['cover'], resp.content)

    def test_should_board_owner_not_see_pin_as_cover(self):
        self.client.login(username=self.board_owner.username, password='password')
        resp = self.client.get(self.board_url)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()['cover'], resp.content)

    def test_should_board_owner_remove_pin(self):
        self.client.login(username=self.board_owner.username, password='password')
        resp = self.client.patch(self.board_url, data={"pins_to_remove": [self.pin.id]})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self.board.pins.exists())


class SubmitterEmailTests(APITestCase):

    def setUp(self):
        super(SubmitterEmailTests, self).setUp()
        self.user = create_user("submitter")
        pin = create_pin(self.user, image=create_image(), tags=[])
        self.board = Board.objects.create(name="board", submitter=self.user)
        self.board.pins.add(pin)

    def tearDown(self):
        _teardown_models()

    def test_should_anonymous_user_not_see_submitter_email_of_pins(self):
        resp = self.client.get(reverse("pin-list"))
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()['results'][0]['submitter']['email'])

    def test_should_anonymous_user_not_see_submitter_email_of_boards(self):
        resp = self.client.get(reverse("board-detail", kwargs={"pk": self.board.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()['submitter']['email'])
        self.assertIsNone(resp.json()['cover']['submitter']['email'])

    def test_should_submitter_see_own_email(self):
        self.client.login(username=self.user.username, password='password')
        resp = self.client.get(reverse("pin-list"))
        self.assertEqual(
            resp.json()['results'][0]['submitter']['email'], self.user.email,
        )


class PinTests(APITestCase):
    _JSON_TYPE = "application/json"

    def setUp(self):
        super(PinTests, self).setUp()
        self.user = create_user("default")
        self.client.login(username=self.user.username, password='password')

    def tearDown(self):
        _teardown_models()

    @mock.patch('core.models.fetch_image', mock_fetch_image)
    def test_pin_from_url_stores_extension_from_image_not_url(self):
        # A valid image fetched from a ".html" URL must be stored with an
        # extension that matches the decoded image, never ".html" (which nginx
        # would serve as text/html, giving stored XSS via an image/HTML
        # polyglot).
        url = 'http://testserver.com/mocked/evil.html'
        post_data = {'url': url, 'referer': 'http://testserver.com/'}
        response = self.client.post(
            reverse("pin-list"), data=post_data, format="json",
        )
        self.assertEqual(
            response.status_code, status.HTTP_201_CREATED, response.json()
        )
        pin = Pin.objects.get(url=url)
        self.assertTrue(
            pin.image.image.name.endswith('.png'), pin.image.image.name
        )
        self.assertFalse(pin.image.image.name.endswith('.html'))

    def test_reject_javascript_referer(self):
        image = create_image()
        response = self.client.post(
            reverse("pin-list"),
            data={
                'image_by_id': image.pk,
                'referer': 'javascript:alert(document.domain)',
            },
            format="json",
        )
        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST, response.json()
        )
        self.assertIn('referer', response.json())
        self.assertFalse(Pin.objects.exists())

    def test_reject_javascript_url(self):
        response = self.client.post(
            reverse("pin-list"),
            data={'url': 'javascript:alert(document.domain)'},
            format="json",
        )
        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST, response.json()
        )
        self.assertIn('url', response.json())
        self.assertFalse(Pin.objects.exists())

    def test_allow_http_referer(self):
        image = create_image()
        create_pin(self.user, image=image, tags=[])
        response = self.client.post(
            reverse("pin-list"),
            data={
                'image_by_id': image.pk,
                'referer': 'https://example.com/source',
            },
            format="json",
        )
        self.assertEqual(
            response.status_code, status.HTTP_201_CREATED, response.json()
        )

    @mock.patch('core.models.fetch_image', mock_fetch_image_with_non_image_content)
    def test_should_not_create_pin_if_url_content_invalid(self):
        url = 'http://testserver.com/mocked/logo-01.png'
        create_url = reverse("pin-list")
        referer = 'http://testserver.com/'
        post_data = {
            'url': url,
            'private': False,
            'referer': referer,
            'description': 'That\'s an Apple!'
        }
        response = self.client.post(create_url, data=post_data, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @mock.patch('core.models.fetch_image', mock_fetch_image_failed)
    def test_should_not_create_pin_if_url_cannot_be_fetched(self):
        create_url = reverse("pin-list")
        post_data = {'url': 'http://testserver.com/mocked/logo-01.png'}
        response = self.client.post(create_url, data=post_data, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json(), {"url": "Cannot fetch image from this URL."},
        )
        self.assertFalse(Pin.objects.exists())

    def test_should_not_fetch_internal_url(self):
        create_url = reverse("pin-list")
        # Internal http(s) hosts pass the scheme check and are refused by the
        # fetch guard, with one opaque message that does not reveal the host.
        for url in (
            'http://127.0.0.1:1/logo.png',
            'http://169.254.169.254/latest/meta-data/',
        ):
            response = self.client.post(
                create_url, data={'url': url}, format="json",
            )
            self.assertEqual(
                response.status_code, status.HTTP_400_BAD_REQUEST, url,
            )
            self.assertEqual(
                response.json(),
                {"url": "Cannot fetch image from this URL."},
            )
        # A non-http(s) scheme is rejected before any fetch is attempted.
        response = self.client.post(
            create_url, data={'url': 'file:///etc/passwd'}, format="json",
        )
        self.assertEqual(
            response.status_code, status.HTTP_400_BAD_REQUEST, response.json(),
        )
        self.assertIn('url', response.json())
        self.assertFalse(Pin.objects.exists())

    @mock.patch('core.models.fetch_image', mock_fetch_image)
    def test_should_create_pin(self):
        url = 'http://testserver.com/mocked/logo-01.png'
        create_url = reverse("pin-list")
        referer = 'http://testserver.com/'
        post_data = {
            'url': url,
            'private': False,
            'referer': referer,
            'description': 'That\'s an Apple!'
        }
        response = self.client.post(create_url, data=post_data, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        pin = Pin.objects.get(url=url)
        self.assertIsNotNone(pin.image.image)

    @mock.patch('core.models.fetch_image', mock_fetch_image)
    def test_post_create_url_with_empty_tags(self):
        url = 'http://testserver.com/mocked/logo-02.png'
        create_url = reverse("pin-list")
        referer = 'http://testserver.com/'
        post_data = {
            'url': url,
            'referer': referer,
            'description': 'That\'s an Apple!',
            'tags': []
        }
        response = self.client.post(create_url, data=post_data, format="json")
        self.assertEqual(
            response.status_code, status.HTTP_201_CREATED, response.json()
        )
        self.assertEqual(Image.objects.count(), 1)
        pin = Pin.objects.get(url=url)
        self.assertIsNotNone(pin.image.image)
        self.assertEqual(pin.tags.count(), 0)

    def test_should_post_create_pin_with_existed_image(self):
        image = create_image()
        create_pin(self.user, image=image, tags=[])
        create_url = reverse("pin-list")
        referer = 'http://testserver.com/'
        post_data = {
            'referer': referer,
            'image_by_id': image.pk,
            'description': 'That\'s something else (probably a CC logo)!',
            'tags': ['random', 'tags'],
        }
        response = self.client.post(create_url, data=post_data, format="json")
        resp_data = response.json()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, resp_data)
        self.assertEqual(
            resp_data['description'],
            'That\'s something else (probably a CC logo)!',
            resp_data
        )
        self.assertEqual(Pin.objects.count(), 2)

    def test_patch_detail_unauthenticated(self):
        image = create_image()
        pin = create_pin(self.user, image, [])
        self.client.logout()
        uri = reverse("pin-detail", kwargs={"pk": pin.pk})
        response = self.client.patch(uri, format='json', data={})
        self.assertEqual(response.status_code, 401, response.data)

    def test_patch_detail(self):
        image = create_image()
        pin = create_pin(self.user, image, [])
        uri = reverse("pin-detail", kwargs={"pk": pin.pk})
        new = {'description': 'Updated description'}

        response = self.client.patch(
            uri, new, format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(Pin.objects.count(), 1)
        self.assertEqual(Pin.objects.get(pk=pin.pk).description, new['description'])

    def test_delete_detail_unauthenticated(self):
        image = create_image()
        pin = create_pin(self.user, image, [])
        uri = reverse("pin-detail", kwargs={"pk": pin.pk})
        self.client.logout()
        resp = self.client.delete(uri)
        self.assertEqual(resp.status_code, 401, resp.data)

    def test_delete_detail(self):
        image = create_image()
        pin = create_pin(self.user, image, [])
        uri = reverse("pin-detail", kwargs={"pk": pin.pk})
        self.client.delete(uri)
        self.assertEqual(Pin.objects.count(), 0)


class PinImageOwnershipTests(APITestCase):
    """A pin may only reuse an image that belongs to its submitter."""

    def setUp(self):
        super(PinImageOwnershipTests, self).setUp()
        self.owner = create_user("image_owner")
        self.other = create_user("other")

    def tearDown(self):
        _teardown_models()

    def _login(self, user):
        self.client.logout()
        self.client.login(username=user.username, password='password')

    def _upload_image(self, user):
        self._login(user)
        with open(TEST_IMAGE_PATH, 'rb') as fp:
            resp = self.client.post(
                reverse("image-list"), {"image": fp}, format="multipart",
            )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        return resp.json()['id']

    def _create_pin(self, user, image_id, private=False):
        self._login(user)
        return self.client.post(
            reverse("pin-list"),
            data={'image_by_id': image_id, 'private': private},
            format="json",
        )

    def _owner_pin(self, private=False):
        image_id = self._upload_image(self.owner)
        resp = self._create_pin(self.owner, image_id, private=private)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        return Pin.objects.get(pk=resp.json()['id'])

    def test_upload_pin_delete_flow(self):
        image_id = self._upload_image(self.owner)
        self.assertEqual(Image.objects.get(pk=image_id).owner_id, self.owner.pk)
        resp = self._create_pin(self.owner, image_id)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)
        pin_id = resp.json()['id']

        resp = self.client.delete(reverse("pin-detail", kwargs={"pk": pin_id}))
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Pin.objects.filter(pk=pin_id).exists())
        self.assertFalse(Image.objects.filter(pk=image_id).exists())

    def test_direct_delete_of_other_users_pin_is_refused(self):
        pin = self._owner_pin()
        self._login(self.other)
        resp = self.client.delete(reverse("pin-detail", kwargs={"pk": pin.pk}))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(Pin.objects.filter(pk=pin.pk).exists())

    def test_cannot_pin_image_of_other_users_public_pin(self):
        pin = self._owner_pin()
        # The image ID of a public pin is part of the public API.
        self.client.logout()
        resp = self.client.get(reverse("pin-detail", kwargs={"pk": pin.pk}))
        image_id = resp.json()['image']['id']
        self.assertEqual(image_id, pin.image_id)

        resp = self._create_pin(self.other, image_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)
        self.assertIn('image_by_id', resp.json())
        self.assertFalse(Pin.objects.filter(submitter=self.other).exists())

        # Owner's pin and image survive anything the other user can do.
        self.assertTrue(Pin.objects.filter(pk=pin.pk).exists())
        self.assertTrue(Image.objects.filter(pk=image_id).exists())

    def test_cannot_pin_image_of_other_users_private_pin(self):
        pin = self._owner_pin(private=True)
        resp = self._create_pin(self.other, pin.image_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)
        # Refused exactly like a nonexistent ID, so existence is not revealed.
        missing = self._create_pin(self.other, pin.image_id + 1000)
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            resp.json()['image_by_id'][0].replace(str(pin.image_id), 'N'),
            missing.json()['image_by_id'][0].replace(str(pin.image_id + 1000), 'N'),
        )

        self.client.logout()
        resp = self.client.get(reverse("pin-list"))
        self.assertEqual(resp.json()['results'], [], resp.content)

    def test_cannot_pin_other_users_unpinned_upload(self):
        image_id = self._upload_image(self.owner)
        resp = self._create_pin(self.other, image_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)
        # The uploader can still pin it afterwards.
        resp = self._create_pin(self.owner, image_id)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)

    def test_cannot_pin_other_users_image_without_owner(self):
        # Images stored before ownership was recorded have no owner.
        image = create_image()
        create_pin(self.owner, image, [])
        resp = self._create_pin(self.other, image.pk)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

        orphan = create_image()
        resp = self._create_pin(self.other, orphan.pk)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, resp.content)

    def test_owner_may_repin_own_image(self):
        pin = self._owner_pin()
        resp = self._create_pin(self.owner, pin.image_id)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.content)

    def test_deleting_pin_keeps_image_used_by_another_pin(self):
        first = self._owner_pin()
        resp = self._create_pin(self.owner, first.image_id)
        second_id = resp.json()['id']

        resp = self.client.delete(reverse("pin-detail", kwargs={"pk": second_id}))
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertTrue(Pin.objects.filter(pk=first.pk).exists())
        self.assertTrue(Image.objects.filter(pk=first.image_id).exists())

        resp = self.client.delete(reverse("pin-detail", kwargs={"pk": first.pk}))
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Image.objects.filter(pk=first.image_id).exists())

    def test_deleting_own_pin_keeps_other_users_pin_on_shared_image(self):
        # Data created before this fix may already share an image across users.
        victim_pin = self._owner_pin()
        attacker_pin = create_pin(self.other, victim_pin.image, [])

        self._login(self.other)
        resp = self.client.delete(
            reverse("pin-detail", kwargs={"pk": attacker_pin.pk}),
        )
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Pin.objects.filter(pk=attacker_pin.pk).exists())
        self.assertTrue(Pin.objects.filter(pk=victim_pin.pk).exists())
        self.assertTrue(Image.objects.filter(pk=victim_pin.image_id).exists())


def _make_image_bytes(fmt, size=(120, 80), mode='RGB'):
    buf = BytesIO()
    PIL.Image.new(mode, size, color='red').save(buf, format=fmt)
    return buf.getvalue()


def _make_png_ihdr_only(width, height):
    sig = b'\x89PNG\r\n\x1a\n'
    ihdr_data = struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)
    ihdr_crc = zlib.crc32(b'IHDR' + ihdr_data) & 0xffffffff
    ihdr = (
        struct.pack('>I', len(ihdr_data))
        + b'IHDR'
        + ihdr_data
        + struct.pack('>I', ihdr_crc)
    )
    iend_crc = zlib.crc32(b'IEND') & 0xffffffff
    iend = struct.pack('>I', 0) + b'IEND' + struct.pack('>I', iend_crc)
    return sig + ihdr + iend


def _make_mock_response(
    status_code=200,
    body=b'',
    content_type='image/png',
    url='http://example.com/pic.png',
):
    headers = {'Content-Length': str(len(body))}
    if content_type is not None:
        headers['Content-Type'] = content_type
    response = requests.Response()
    response.status_code = status_code
    response.url = url
    response.headers.update(headers)
    response.raw = urllib3.HTTPResponse(
        body=BytesIO(body),
        headers=headers,
        status=status_code,
        preload_content=False,
    )
    return response


def _public_addrinfo(host, port):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]


class CreateForUrlValidationTests(APITestCase):
    """Offline tests for pinry#403: fetched response & image validation."""

    def setUp(self):
        super(CreateForUrlValidationTests, self).setUp()
        self.media_dir = tempfile.mkdtemp(prefix='pinry-test-media-')
        self._media_override = override_settings(MEDIA_ROOT=self.media_dir)
        self._media_override.enable()
        self.user = create_user("url_validator")
        self.client.login(username=self.user.username, password='password')

    def tearDown(self):
        _teardown_models()
        self._media_override.disable()
        shutil.rmtree(self.media_dir, ignore_errors=True)

    def _assert_no_orphans(self):
        self.assertEqual(Pin.objects.count(), 0)
        self.assertEqual(Image.objects.count(), 0)
        self.assertEqual(Thumbnail.objects.count(), 0)
        saved_files = [
            os.path.join(root, name)
            for root, _, files in os.walk(self.media_dir)
            for name in files
        ]
        self.assertEqual(saved_files, [])

    def _patch_http(self, side_effect_or_response):
        if isinstance(side_effect_or_response, Exception) or callable(
            side_effect_or_response
        ):
            get_patch = mock.patch(
                'requests.Session.get', side_effect=side_effect_or_response,
            )
        else:
            get_patch = mock.patch(
                'requests.Session.get', return_value=side_effect_or_response,
            )
        resolve_patch = mock.patch(
            'core.fetch._resolve', side_effect=_public_addrinfo,
        )
        return resolve_patch, get_patch

    def test_non_2xx_http_status_rejected_in_create_for_url_and_api(self):
        valid_png = _make_image_bytes('PNG')
        cases = [
            ('404_html', 404, b'<html><body>404 Not Found</body></html>', 'text/html'),
            ('404_png_placeholder', 404, valid_png, 'image/png'),
            ('500_error', 500, b'<html>Internal Server Error</html>', 'text/html'),
            ('403_png_hotlink', 403, valid_png, 'image/png'),
        ]
        url = 'http://example.com/missing.png'
        for name, code, body, content_type in cases:
            with self.subTest(case=name):
                resolve_p, get_p = self._patch_http(
                    lambda *a, _c=code, _b=body, _ct=content_type, **kw: _make_mock_response(
                        status_code=_c, body=_b, content_type=_ct, url=url,
                    )
                )
                with resolve_p, get_p:
                    with self.assertRaises(ImageFetchError):
                        Image.objects.create_for_url(url, owner=self.user)
                    self._assert_no_orphans()

                    resp = self.client.post(
                        reverse("pin-list"),
                        data={'url': url},
                        format="json",
                    )
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, name)
                self.assertIn('url', resp.json())
                self._assert_no_orphans()

    def test_200_non_image_and_empty_body_rejected(self):
        cases = [
            ('html_page', b'<!doctype html><html><body>Hello</body></html>', 'text/html'),
            ('json_body', b'{"error": "not an image"}', 'application/json'),
            ('empty_body', b'', 'image/png'),
        ]
        url = 'http://example.com/page'
        for name, body, content_type in cases:
            with self.subTest(case=name):
                resolve_p, get_p = self._patch_http(
                    lambda *a, _b=body, _ct=content_type, **kw: _make_mock_response(
                        status_code=200, body=_b, content_type=_ct, url=url,
                    )
                )
                with resolve_p, get_p:
                    self.assertIsNone(
                        Image.objects.create_for_url(url, owner=self.user)
                    )
                    self._assert_no_orphans()

                    resp = self.client.post(
                        reverse("pin-list"),
                        data={'url': url},
                        format="json",
                    )
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, name)
                self.assertIn('url', resp.json())
                self._assert_no_orphans()

    def test_200_corrupt_or_truncated_image_bytes_rejected_without_orphans(self):
        png = _make_image_bytes('PNG', (200, 200))
        jpg = _make_image_bytes('JPEG', (200, 200))
        gif = _make_image_bytes('GIF', (200, 200))
        webp = _make_image_bytes('WEBP', (200, 200))
        cases = [
            ('corrupt_png_header', png[:33] + b'garbage' * 10, 'image/png'),
            ('truncated_png_tail', png[:-20], 'image/png'),
            ('png_without_idat', png[:33] + png[-12:], 'image/png'),
            ('truncated_jpeg', jpg[:-100], 'image/jpeg'),
            ('truncated_gif', gif[:-50], 'image/gif'),
            ('truncated_webp', webp[:-20], 'image/webp'),
            ('zero_dimension_png', _make_png_ihdr_only(0, 0), 'image/png'),
            ('decompression_bomb_png', _make_png_ihdr_only(50000, 50000), 'image/png'),
        ]
        url = 'http://example.com/corrupt.png'
        for name, body, content_type in cases:
            with self.subTest(case=name):
                resolve_p, get_p = self._patch_http(
                    lambda *a, _b=body, _ct=content_type, **kw: _make_mock_response(
                        status_code=200, body=_b, content_type=_ct, url=url,
                    )
                )
                with resolve_p, get_p:
                    self.assertIsNone(
                        Image.objects.create_for_url(url, owner=self.user),
                        name,
                    )
                    self._assert_no_orphans()

                    resp = self.client.post(
                        reverse("pin-list"),
                        data={'url': url},
                        format="json",
                    )
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, name)
                self.assertIn('url', resp.json())
                self._assert_no_orphans()

    def test_request_exception_rejected_cleanly(self):
        url = 'http://example.com/timeout.png'
        for exc in (
            requests.Timeout('timed out'),
            requests.ConnectionError('connection refused'),
        ):
            with self.subTest(exc=type(exc).__name__):
                resolve_p, get_p = self._patch_http(exc)
                with resolve_p, get_p:
                    with self.assertRaises(ImageFetchError):
                        Image.objects.create_for_url(url, owner=self.user)
                    self._assert_no_orphans()

                    resp = self.client.post(
                        reverse("pin-list"),
                        data={'url': url},
                        format="json",
                    )
                self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn('url', resp.json())
                self._assert_no_orphans()

    def test_image_upload_endpoint_rejects_truncated_jpeg_without_orphans(self):
        trunc_jpg = _make_image_bytes('JPEG', (200, 200))[:-100]
        uploaded = SimpleUploadedFile('trunc.jpg', trunc_jpg, content_type='image/jpeg')
        resp = self.client.post(
            reverse("image-list"),
            {'image': uploaded},
            format="multipart",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('image', resp.json())
        self._assert_no_orphans()

    def test_thumbnail_failure_rolls_back_db_and_deletes_saved_file(self):
        url = 'http://example.com/pic.png'
        body = _make_image_bytes('PNG', (120, 80))
        resolve_p, get_p = self._patch_http(
            lambda *a, **kw: _make_mock_response(
                status_code=200, body=body, content_type='image/png', url=url,
            )
        )
        with resolve_p, get_p, mock.patch(
            'core.models.Thumbnail.objects.get_or_create_at_sizes',
            side_effect=OSError('thumbnail write failed'),
        ):
            self.assertIsNone(
                Image.objects.create_for_url(url, owner=self.user)
            )
            self._assert_no_orphans()

            resp = self.client.post(
                reverse("pin-list"),
                data={'url': url},
                format="json",
            )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('url', resp.json())
        self._assert_no_orphans()

    def test_valid_image_urls_succeed_with_dimensions_and_thumbnails(self):
        cases = [
            ('png', 'PNG', '.png', 'image/png', 'http://example.com/pic.png?w=800&v=2#top'),
            ('jpeg_octet_stream', 'JPEG', '.jpg', 'application/octet-stream', 'http://example.com/download?id=42'),
            ('gif', 'GIF', '.gif', 'image/gif', 'http://example.com/anim.gif'),
            ('webp', 'WEBP', '.webp', 'image/webp', 'http://example.com/photo.webp?fmt=auto'),
        ]
        for name, fmt, expected_ext, content_type, url in cases:
            with self.subTest(case=name):
                body = _make_image_bytes(fmt, (120, 80))
                resolve_p, get_p = self._patch_http(
                    _make_mock_response(
                        status_code=200,
                        body=body,
                        content_type=content_type,
                        url=url,
                    )
                )
                with resolve_p, get_p:
                    resp = self.client.post(
                        reverse("pin-list"),
                        data={'url': url, 'referer': 'http://example.com/'},
                        format="json",
                    )
                self.assertEqual(
                    resp.status_code, status.HTTP_201_CREATED, resp.content
                )
                data = resp.json()
                self.assertEqual(data['image']['width'], 120)
                self.assertEqual(data['image']['height'], 80)
                self.assertIsNotNone(data['image']['standard'])
                self.assertIsNotNone(data['image']['thumbnail'])
                self.assertIsNotNone(data['image']['square'])
                pin = Pin.objects.get(pk=data['id'])
                self.assertTrue(
                    pin.image.image.name.endswith(expected_ext),
                    pin.image.image.name,
                )
                self.assertGreater(pin.image.image.size, 0)
                _teardown_models()
