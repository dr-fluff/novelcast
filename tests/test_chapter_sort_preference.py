from types import SimpleNamespace

from novelcast.api.routes.pages.preferences import get_chapter_sort_preference


class SettingsStub:
    def __init__(self, saved_sort=None):
        self.saved_sort = saved_sort

    def get_user_preference(self, user_id, key, default):
        return self.saved_sort if self.saved_sort is not None else default


def test_chapter_sort_cookie_is_used_without_a_signed_in_user():
    request = SimpleNamespace(cookies={"novelcast_chapter_sort": "desc"})

    assert get_chapter_sort_preference(request, None, SettingsStub()) == "desc"


def test_chapter_sort_cookie_overrides_a_stale_saved_preference():
    request = SimpleNamespace(
        cookies={
            "novelcast_chapter_sort": "desc",
            "novelcast_device_id": "device_123",
        }
    )

    assert get_chapter_sort_preference(request, {"id": 1}, SettingsStub("asc")) == "desc"


def test_saved_chapter_sort_is_used_when_no_cookie_is_present():
    request = SimpleNamespace(cookies={"novelcast_device_id": "device_123"})

    assert get_chapter_sort_preference(request, {"id": 1}, SettingsStub("desc")) == "desc"


def test_invalid_chapter_sort_values_fall_back_to_ascending():
    request = SimpleNamespace(
        cookies={
            "novelcast_chapter_sort": "sideways",
            "novelcast_device_id": "device_123",
        }
    )

    assert get_chapter_sort_preference(request, {"id": 1}, SettingsStub("sideways")) == "asc"


def test_non_string_saved_chapter_sort_falls_back_to_ascending():
    request = SimpleNamespace(cookies={"novelcast_device_id": "device_123"})

    assert get_chapter_sort_preference(request, {"id": 1}, SettingsStub({"sort": "desc"})) == "asc"
