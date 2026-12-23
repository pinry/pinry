from django.urls import reverse
from rest_framework.test import APITestCase

from core.models import Board
from .helpers import create_image, create_pin, create_user


class FilterTests(APITestCase):
    """An unknown filter option is ignored silently, so check the results."""

    def setUp(self):
        self.user = create_user("one")
        other = create_user("two")
        self.pin = create_pin(self.user, create_image(), ["mine"])
        other_pin = create_pin(other, create_image(), ["other"])
        self.board = Board.objects.create(name="mine", submitter=self.user)
        self.board.pins.add(self.pin)
        other_board = Board.objects.create(name="other", submitter=other)
        other_board.pins.add(other_pin)

    def _ids(self, view, **query):
        data = self.client.get(reverse(view), query).json()
        results = data["results"] if isinstance(data, dict) else data
        return [item["id"] for item in results]

    def test_pins_by_submitter(self):
        self.assertEqual(
            self._ids("pin-list", submitter__username=self.user.username),
            [self.pin.id],
        )

    def test_pins_by_tag(self):
        self.assertEqual(self._ids("pin-list", tags__name="mine"), [self.pin.id])

    def test_pins_by_board(self):
        self.assertEqual(self._ids("pin-list", pins__id=self.board.id), [self.pin.id])

    def test_boards_by_submitter(self):
        for view in ("board-list", "board-auto-complete-list"):
            with self.subTest(view=view):
                self.assertEqual(
                    self._ids(view, submitter__username=self.user.username),
                    [self.board.id],
                )
