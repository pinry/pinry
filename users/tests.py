from django.test import Client, TestCase
from django.test.utils import override_settings

import mock
from django.urls import reverse
from rest_framework.reverse import reverse as drf_reverse

from .auth.backends import CombinedAuthBackend
from .models import User


def mock_requests_get(url, headers=None):
    response = mock.Mock(content=open('docs/src/imgs/logo-dark.png', 'rb').read())
    return response


class CombinedAuthBackendTest(TestCase):
    def setUp(self):
        self.backend = CombinedAuthBackend()
        self.username = 'jdoe'
        self.email = 'jdoe@example.com'
        self.password = 'password'
        User.objects.create_user(username=self.username, email=self.email, password=self.password)

    def test_authenticate_username(self):
        self.assertTrue(self.backend.authenticate(username=self.username, password=self.password))

    def test_authenticate_email(self):
        self.assertTrue(self.backend.authenticate(username=self.email, password=self.password))

    def test_authenticate_wrong_password(self):
        self.assertIsNone(self.backend.authenticate(username=self.username, password='wrong-password'))

    def test_authenticate_unknown_user(self):
        self.assertIsNone(self.backend.authenticate(username='wrong-username', password='wrong-password'))


class CreateUserTest(TestCase):
    def test_create_post(self):
        data = {
            'username': 'jdoe',
            'email': 'jdoe@example.com',
            'password': 'password',
            'password_repeat': 'password',
        }
        response = self.client.post(
            reverse('users:user-list'),
            data=data,
        )
        self.assertEqual(response.status_code, 201)

    @override_settings(ALLOW_NEW_REGISTRATIONS=False)
    def test_create_post_not_allowed(self):
        data = {
            'username': 'jdoe',
            'email': 'jdoe@example.com',
            'password': 'password',
            'password_repeat': 'password',

        }
        response = self.client.post(
            reverse('users:user-list'),
            data=data,
        )
        self.assertEqual(response.status_code, 401)


class LogoutViewTest(TestCase):
    def setUp(self):
        User.objects.create_user(username='jdoe', password='password')
        self.client.login(username='jdoe', password='password')

    def test_logout_view(self):
        response = self.client.get(reverse('users:logout'))
        self.assertEqual(response.status_code, 302)


class ProfileViewTest(TestCase):
    def setUp(self):
        self.first_user = User.objects.create_user(username='jdoe', password='password')
        self.second_user = User.objects.create_user(username='judy', password='password')
        self.client.login(username='jdoe', password='password')

    def test_should_have_access_to_token(self):
        from rest_framework.authtoken.models import Token
        url = drf_reverse('users:public-user-list')
        response = self.client.get(f"{url}?username={self.first_user.username}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['token'], Token.objects.get(user=self.first_user).key)

    def test_should_have_no_access_to_token_of_other_user(self):
        url = drf_reverse('users:public-user-list')
        response = self.client.get(f"{url}?username={self.second_user.username}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['token'], None)


class UserEmailVisibilityTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='jdoe', email='jdoe@example.com', password='password',
        )
        User.objects.create_user(
            username='judy', email='judy@example.com', password='password',
        )
        self.url = "{}?username=jdoe".format(drf_reverse('users:public-user-list'))

    def test_should_anonymous_user_not_see_email(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data[0]['username'], 'jdoe')
        self.assertIsNone(response.data[0]['email'])

    def test_should_other_user_not_see_email(self):
        self.client.login(username='judy', password='password')
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data[0]['email'])

    def test_should_user_see_own_email(self):
        self.client.login(username='jdoe', password='password')
        response = self.client.get(self.url)
        self.assertEqual(response.data[0]['email'], 'jdoe@example.com')
        self.assertIsNotNone(response.data[0]['token'])

        response = self.client.get(drf_reverse('users:user-list'))
        self.assertEqual(response.data[0]['email'], 'jdoe@example.com')


class LoginOriginTest(TestCase):
    """Browsers send Origin on login; Django compares it with scheme and host."""

    def setUp(self):
        User.objects.create_user(username='jdoe', password='password')

    def _login(self, host, origin, **headers):
        client = Client(enforce_csrf_checks=True, HTTP_HOST=host, **headers)
        client.get(reverse('users:user-list'))
        return client.post(
            reverse('users:login'),
            data={'username': 'jdoe', 'password': 'password'},
            content_type='application/json',
            HTTP_ORIGIN=origin,
            HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value,
        ).status_code

    def test_plain_http_with_port(self):
        self.assertEqual(self._login('localhost:8080', 'http://localhost:8080'), 200)

    def test_https_proxy(self):
        status = self._login(
            'pinry.example', 'https://pinry.example', HTTP_X_FORWARDED_PROTO='https',
        )
        self.assertEqual(status, 200)

    def test_foreign_origin_is_rejected(self):
        self.assertEqual(self._login('pinry.example', 'http://evil.example'), 403)
