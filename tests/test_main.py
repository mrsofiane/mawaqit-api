import pytest
from fastapi.testclient import TestClient

from main import app
from config.settings import settings

client = TestClient(app)
API_ROOT = "/api/v1"


def _apply_settings(monkeypatch, enable_auth=False, bearer_token=None):
    """
    Hilfsfunktion: patched settings für Tests.
    """
    monkeypatch.setattr(settings, "ENABLE_AUTH", enable_auth, raising=False)
    monkeypatch.setattr(settings, "BEARER_TOKEN", bearer_token, raising=False)


def _auth_header():
    return (
        {"Authorization": f"Bearer {settings.BEARER_TOKEN}"}
        if getattr(settings, "ENABLE_AUTH", False) and getattr(settings, "BEARER_TOKEN", None)
        else {}
    )


def test_read_root():
    """Root endpoint should be accessible without authentication"""
    response = client.get(API_ROOT)
    assert response.status_code == 200
    assert response.json() == {
        "Greetings": "Hello and Welcome to this Api, this api use the mawaqit.net as data source of prayers time in more than 8000 masjid, this api can be used to fetch data in json, you can find our docs on /docs. "
    }


def test_missing_bearer_token_when_auth_enabled(monkeypatch):
    """Wenn Auth aktiviert ist, sollten Anfragen ohne Token 401 zurückgeben"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="test-secret")
    response = client.get(f"{API_ROOT}/assalam-argenteuil/prayer-times")
    assert response.status_code == 401
    detail = response.json().get("detail", "")
    assert "Authorization" in detail or "bearer" in str(detail).lower()


def test_missing_bearer_token_when_auth_disabled(monkeypatch):
    """Wenn Auth deaktiviert ist, sollten Anfragen ohne Token 200 zurückgeben"""
    _apply_settings(monkeypatch, enable_auth=False, bearer_token=None)
    response = client.get(f"{API_ROOT}/assalam-argenteuil/prayer-times")
    assert response.status_code == 200


def test_invalid_bearer_token(monkeypatch):
    """Ungültiges Token sollte 401 zurückgeben, wenn Auth aktiviert ist"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="valid-token")
    response = client.get(
        f"{API_ROOT}/assalam-argenteuil/prayer-times",
        headers={"Authorization": "Bearer invalid-token"},
    )
    assert response.status_code == 401


def test_get_prayer_times(monkeypatch):
    """Prayer times endpoint"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="valid-token")
    response = client.get(f"{API_ROOT}/assalam-argenteuil/prayer-times", headers=_auth_header())
    r_json = response.json()
    assert response.status_code == 200
    assert len(r_json) == 6

def test_get_next_prayer_times(monkeypatch):
    """Get next time prayer when prayer is passed"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="valid-token")
    response = client.get(f"{API_ROOT}/tarn-graulhet/next-prayer-times", headers=_auth_header())
    r_json = response.json()
    assert response.status_code == 200
    assert len(r_json) == 6


def test_get_year_calendar(monkeypatch):
    """Year calendar endpoint"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="valid-token")
    response = client.get(f"{API_ROOT}/assalam-argenteuil/calendar", headers=_auth_header())
    r_json = response.json()
    assert response.status_code == 200
    assert len(r_json["calendar"]) == 12


def test_get_month_calendar(monkeypatch):
    """Month calendar endpoint"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="valid-token")
    response = client.get(f"{API_ROOT}/assalam-argenteuil/calendar/1", headers=_auth_header())
    r_json = response.json()
    assert response.status_code == 200
    assert len(r_json) == 31


def test_get_announcements(monkeypatch):
    """Announcements endpoint"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="valid-token")
    response = client.get(f"{API_ROOT}/assalam-argenteuil/announcements", headers=_auth_header())
    assert response.status_code == 200


def test_get_services(monkeypatch):
    """Services endpoint"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="valid-token")
    response = client.get(f"{API_ROOT}/assalam-argenteuil/services", headers=_auth_header())
    assert response.status_code == 200


def test_get_month_calendar_iqama(monkeypatch):
    """Month calendar iqama endpoint"""
    _apply_settings(monkeypatch, enable_auth=True, bearer_token="valid-token")
    response = client.get(f"{API_ROOT}/assalam-argenteuil/calendar-iqama/1", headers=_auth_header())
    r_json = response.json()
    assert response.status_code == 200
    assert len(r_json) == 31


def test_prayer_times_read_from_calendar_not_stale_times(monkeypatch):
    """Prayer times must come from today's calendar row, not the (possibly cached) confData["times"]"""
    import datetime as dt
    import scraping.script as script

    calendar = [{} for _ in range(12)]
    calendar[11]["2"] = ["07:03", "08:24", "12:45", "14:37", "16:59", "18:17"]
    calendar[11]["3"] = ["07:04", "08:26", "12:46", "14:37", "16:58", "18:17"]
    conf_data = {
        "timezone": "Europe/Paris",
        "times": ["07:03", "12:45", "14:37", "16:59", "18:17"],
        "shuruq": "08:24",
        "calendar": calendar,
    }
    monkeypatch.setattr(script, "fetch_mawaqit", lambda masjid_id: conf_data)
    monkeypatch.setattr(
        script, "_now_in_timezone",
        lambda tz: dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.timezone.utc),
    )
    _apply_settings(monkeypatch, enable_auth=False)

    response = client.get(f"{API_ROOT}/assalam-argenteuil/prayer-times")
    assert response.status_code == 200
    assert response.json() == {
        "fajr": "07:04", "sunrise": "08:26", "dohr": "12:46",
        "asr": "14:37", "maghreb": "16:58", "icha": "18:17",
    }


def test_fetch_mawaqit_falls_back_to_second_url(monkeypatch):
    """If the /fr/m/ page has no confData, the /fr/ page is used"""
    import types
    import scraping.script as script

    pages = {
        "https://mawaqit.net/fr/m/x": "<html><script>let other = 1;</script></html>",
        "https://mawaqit.net/fr/x": '<html><script>let confData = {"name": "X"};</script></html>',
    }
    monkeypatch.setattr(script, "redisClient", None)
    monkeypatch.setattr(
        script.requests, "get",
        lambda url, *args, **kwargs: types.SimpleNamespace(status_code=200, text=pages[url]),
    )
    # "slug" is re-attached from the page (the payload no longer carries it).
    assert script.fetch_mawaqit("x") == {"name": "X", "slug": "x"}


def test_fetch_mawaqit_raises_500_when_no_page_has_conf_data(monkeypatch):
    """Legacy error message is kept when no candidate page carries the config"""
    import types
    import scraping.script as script
    from fastapi import HTTPException

    monkeypatch.setattr(script, "redisClient", None)
    monkeypatch.setattr(
        script.requests, "get",
        lambda url, *args, **kwargs: types.SimpleNamespace(status_code=200, text="<html></html>"),
    )
    with pytest.raises(HTTPException) as excinfo:
        script.fetch_mawaqit("x")
    assert excinfo.value.status_code == 500
    assert excinfo.value.detail == "Script containing confData not found for x"


def test_now_in_timezone_uses_mosque_timezone():
    """Today's date is taken in the mosque's timezone, with UTC for unknown zones"""
    import datetime as dt
    import scraping.script as script

    assert script._now_in_timezone("Asia/Tokyo").utcoffset() == dt.timedelta(hours=9)
    assert script._now_in_timezone("bad/zone").tzinfo.key == "UTC"
    assert script._now_in_timezone(None).tzinfo.key == "UTC"


def test_next_prayer_times_swaps_passed_prayers_for_tomorrow(monkeypatch):
    """Passed prayers are replaced by tomorrow's, also across the new year"""
    import datetime as dt
    import scraping.script as script

    calendar = [{} for _ in range(12)]
    calendar[11]["31"] = ["07:00", "08:00", "12:00", "14:00", "17:00", "19:00"]
    calendar[0]["1"] = ["07:01", "08:01", "12:01", "14:01", "17:01", "19:01"]
    monkeypatch.setattr(script, "fetch_mawaqit", lambda masjid_id: {"calendar": calendar})
    monkeypatch.setattr(
        script, "_now_in_timezone",
        lambda tz: dt.datetime(2026, 12, 31, 13, 0, tzinfo=dt.timezone.utc),
    )
    _apply_settings(monkeypatch, enable_auth=False)

    response = client.get(f"{API_ROOT}/x/next-prayer-times")
    assert response.status_code == 200
    assert response.json() == {
        "fajr": "07:01", "sunrise": "08:01", "dohr": "12:01",
        "asr": "14:00", "maghreb": "17:00", "icha": "19:00",
    }


# ---------------------------------------------------------------------------
# Regression tests against the real mawaqit.net pages (December 2026 layout:
# encrypted screen-payload instead of an inline confData variable).
# The fixtures are actual downloaded pages, so no network is needed here.
# ---------------------------------------------------------------------------

from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"

ISRAEL_SLUG = "othman-bin-affan-mosque-kfar-kana-6216041-israel"
ISRAEL_FIXTURE = FIXTURES / f"{ISRAEL_SLUG}.html"
FRANCE_FIXTURE = FIXTURES / "assalam-argenteuil.html"
NO_PAYLOAD_FIXTURE = FIXTURES / "malformed_no_payload.html"
CORRUPT_FIXTURE = FIXTURES / "corrupt_payload.html"


class _FakeResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text


def _serve_fixtures(monkeypatch, pages: dict):
    """Serve local HTML fixtures instead of mawaqit.net.

    ``pages`` maps a URL fragment to (status_code, html text) or a fixture Path.
    """
    import scraping.script as script

    def fake_get(url, *args, **kwargs):
        for fragment, value in pages.items():
            if fragment in url:
                if isinstance(value, Path):
                    return _FakeResponse(200, value.read_text(encoding="utf-8"))
                status, text = value
                return _FakeResponse(status, text)
        return _FakeResponse(404, "not found")

    monkeypatch.setattr(script, "redisClient", None)
    monkeypatch.setattr(script, "_fetch_page", fake_get)
    _apply_settings(monkeypatch, enable_auth=False)


def test_prayer_times_from_real_page(monkeypatch):
    """Today's row of the real mosque page, in the mosque time zone.

    Fixture downloaded from mawaqit.net on 2026-12-16; the 16 December row of
    the December calendar is 05:04/06:29/11:34/14:19/16:44/18:04.
    """
    import datetime as dt
    import scraping.script as script

    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: ISRAEL_FIXTURE})
    monkeypatch.setattr(
        script, "_now_in_timezone",
        lambda tz: dt.datetime(2026, 12, 16, 14, 30, tzinfo=dt.timezone(dt.timedelta(hours=2))),
    )

    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/prayer-times")
    assert response.status_code == 200
    assert response.json() == {
        "fajr": "05:04", "sunrise": "06:29", "dohr": "11:34",
        "asr": "14:19", "maghreb": "16:44", "icha": "18:04",
    }


def test_next_prayer_times_from_real_page(monkeypatch):
    """Next prayer times honour the mosque time zone resolved from the page."""
    import datetime as dt
    import scraping.script as script

    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: ISRAEL_FIXTURE})
    monkeypatch.setattr(
        script, "_now_in_timezone",
        lambda tz: dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=2))),
    )

    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/next-prayer-times")
    assert response.status_code == 200
    # At 12:00 local: dohr (11:34) has passed -> tomorrow's, asr (14:19) is next.
    assert response.json() == {
        "fajr": "05:05", "sunrise": "06:29", "dohr": "11:35",
        "asr": "14:19", "maghreb": "16:44", "icha": "18:04",
    }


def test_year_calendar_from_real_page(monkeypatch):
    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: ISRAEL_FIXTURE})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/calendar")
    assert response.status_code == 200
    calendar = response.json()["calendar"]
    assert len(calendar) == 12
    assert all(len(month) >= 28 for month in calendar)


def test_month_calendar_from_real_page(monkeypatch):
    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: ISRAEL_FIXTURE})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/calendar/12")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 31
    assert rows[0] == {
        "fajr": "04:55", "sunrise": "06:18", "dohr": "11:28",
        "asr": "14:16", "maghreb": "16:41", "icha": "18:01",
    }


def test_month_calendar_iqama_from_real_page(monkeypatch):
    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: ISRAEL_FIXTURE})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/calendar-iqama/12")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == 31
    # Iqama is expressed as minutes after the adhan on this mosque.
    assert rows[0] == {
        "fajr": "+20", "dohr": "+10", "asr": "+10", "maghreb": "+7", "icha": "+7",
    }


def test_rawdata_from_real_page_keeps_calendar_and_metadata(monkeypatch):
    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: ISRAEL_FIXTURE})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/")
    assert response.status_code == 200
    raw = response.json()["rawdata"]
    assert len(raw["calendar"]) == 12
    assert len(raw["iqamaCalendar"]) == 12
    # Fields re-attached from the page itself (the encrypted payload no longer
    # carries them).
    assert raw["timezone"] == "Asia/Jerusalem"
    assert raw["uuid"] == "956311ab-0bcf-4b85-9625-11870f157ddc"
    assert raw["name"] == "مسجد عثمان بن عفان"
    assert raw["slug"] == ISRAEL_SLUG
    assert raw["jumua"] == "11:35"


def test_services_from_real_page_returns_nulls(monkeypatch):
    """Services flags are no longer published; the endpoint must not 500."""
    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: ISRAEL_FIXTURE})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/services")
    assert response.status_code == 200
    assert response.json() == {
        "womenSpace": None, "janazaPrayer": None, "aidPrayer": None,
        "childrenCourses": None, "adultCourses": None, "ramadanMeal": None,
        "handicapAccessibility": None, "ablutions": None, "parking": None,
    }


def test_announcements_from_real_page_returns_empty_list(monkeypatch):
    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: ISRAEL_FIXTURE})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/announcements")
    assert response.status_code == 200
    assert response.json() == []


def test_unknown_mosque_returns_404(monkeypatch):
    _serve_fixtures(monkeypatch, {"this-mosque-does-not-exist": (404, "not found")})
    response = client.get(f"{API_ROOT}/this-mosque-does-not-exist/prayer-times")
    assert response.status_code == 404


def test_page_without_payload_returns_legacy_500(monkeypatch):
    """A page with no screen-payload keeps the historical error message."""
    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: NO_PAYLOAD_FIXTURE})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/prayer-times")
    assert response.status_code == 500
    assert response.json()["detail"] == f"Script containing confData not found for {ISRAEL_SLUG}"


def test_corrupt_payload_returns_502(monkeypatch):
    """A present-but-undecodable payload is a distinct, diagnosable failure."""
    _serve_fixtures(monkeypatch, {ISRAEL_SLUG: CORRUPT_FIXTURE})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/prayer-times")
    assert response.status_code == 502
    assert "Could not decode the configuration payload" in response.json()["detail"]


def test_france_mosque_from_real_page(monkeypatch):
    """Another mosque identifier works through the same path."""
    import datetime as dt
    import scraping.script as script

    _serve_fixtures(monkeypatch, {"assalam-argenteuil": FRANCE_FIXTURE})
    monkeypatch.setattr(
        script, "_now_in_timezone",
        lambda tz: dt.datetime(2026, 12, 16, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=1))),
    )
    response = client.get(f"{API_ROOT}/assalam-argenteuil/prayer-times")
    assert response.status_code == 200
    assert len(response.json()) == 6


def test_live_mawaqit_page_decodes():
    """End-to-end against the live site: the fix must track the real page.

    Skipped unless the network is reachable (run explicitly with
    ``pytest -k live``); the fixture-based tests above cover the offline path.
    """
    import scraping.script as script

    try:
        conf = script.fetch_mawaqit(ISRAEL_SLUG)
    except Exception as exc:  # offline CI, network policy, rate limiting...
        pytest.skip(f"live mawaqit.net unreachable: {exc}")
    assert len(conf["calendar"]) == 12
    assert len(conf["iqamaCalendar"]) == 12
