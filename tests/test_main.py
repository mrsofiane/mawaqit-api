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
    monkeypatch.setattr(script.requests, "get", lambda url, *args, **kwargs: types.SimpleNamespace(status_code=200, text=pages[url]))
    # "slug" is re-attached from the page (the payload no longer carries it).
    assert script.fetch_mawaqit("x") == {"name": "X", "slug": "x"}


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
# Regression tests for the December 2026 mawaqit.net layout: the configuration
# is embedded as an encrypted <script id="screen-payload"> instead of a plain
# var confData. Test payloads are synthesized with the inverse of the frontend
# decoder, so no HTML fixtures are needed; the live test at the bottom guards
# against real-page drift.
# ---------------------------------------------------------------------------

import base64 as _base64
import json as _json

import pytest

import scraping.script as script

ISRAEL_SLUG = "othman-bin-affan-mosque-kfar-kana-6216041-israel"
ISRAEL_UUID = "956311ab-0bcf-4b85-9625-11870f157ddc"


def _encrypt_conf(conf: dict, key: str = script.PAYLOAD_KEY) -> str:
    """Inverse of the frontend decoder: build an encrypted screen-payload."""
    raw = _json.dumps(conf).encode()
    salt = bytes(range(16))
    out = bytearray(salt)
    for i, byte in enumerate(raw):
        out.append(byte ^ salt[i % 16] ^ ord(key[i % 32]))
    return _base64.b64encode(bytes(out)).decode()


def _page(payload: str = "", with_payload: bool = True) -> str:
    script_tag = (
        f'<script type="application/octet-stream" id="screen-payload">{payload}</script>'
        if with_payload
        else ""
    )
    return f"""<html><head><meta property="og:title" content="مسجد اختبار"/></head><body>
<script>let site = 'https://mawaqit.net';
let latitude = 32.750474;
let longitude = 35.3400398;
let locale = 'fr-IL';
let mosqueId = 47153
</script>
<div id="weather" data-remote="/api/2.0/mosque/{ISRAEL_UUID}/weather?unit=C"></div>
{script_tag}
</body></html>"""


def _sample_conf() -> dict:
    return {
        "calendar": [
            {
                "1": ["05:12", "06:36", "11:42", "14:27", "16:52", "18:13"],
                "16": ["05:04", "06:29", "11:34", "14:19", "16:44", "18:04"],
                "17": ["05:05", "06:29", "11:35", "14:19", "16:44", "18:04"],
            }
            for _ in range(12)
        ],
        "iqamaCalendar": [{"1": ["+20", "+10", "+10", "+7", "+7"]} for _ in range(12)],
        "jumua": "11:35",
        "temperatureEnabled": True,
    }


class _FakeResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


def _serve(monkeypatch, pages: dict):
    """pages maps a URL fragment to (status_code, text)."""
    def fake_get(url, *args, **kwargs):
        for fragment, (status, text) in pages.items():
            if fragment in url:
                return _FakeResponse(status, text)
        return _FakeResponse(404, "not found")

    monkeypatch.setattr(script, "redisClient", None)
    monkeypatch.setattr(script.requests, "get", fake_get)
    _apply_settings(monkeypatch, enable_auth=False)


def test_screen_payload_round_trip():
    """The decoder must recover the config from an encrypted payload."""
    conf = _sample_conf()
    parsed = script._parse_page(
        ISRAEL_SLUG, f"https://mawaqit.net/fr/{ISRAEL_SLUG}", _page(_encrypt_conf(conf))
    )
    assert parsed["calendar"] == conf["calendar"]
    assert parsed["iqamaCalendar"] == conf["iqamaCalendar"]
    assert parsed["jumua"] == "11:35"


def test_screen_payload_page_enrichment():
    """Metadata the payload no longer carries is re-attached from the page."""
    parsed = script._parse_page(
        ISRAEL_SLUG, f"https://mawaqit.net/fr/{ISRAEL_SLUG}", _page(_encrypt_conf(_sample_conf()))
    )
    assert parsed["timezone"] == "Asia/Jerusalem"  # resolved from the page coordinates
    assert parsed["uuid"] == ISRAEL_UUID
    assert parsed["slug"] == ISRAEL_SLUG
    assert parsed["name"] == "مسجد اختبار"
    assert parsed["mosqueId"] == "47153"


def test_prayer_times_endpoint_with_encrypted_page(monkeypatch):
    import datetime as dt

    _serve(monkeypatch, {ISRAEL_SLUG: (200, _page(_encrypt_conf(_sample_conf())))})
    monkeypatch.setattr(
        script, "_now_in_timezone",
        lambda tz: dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=2))),
    )
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/prayer-times")
    assert response.status_code == 200
    assert response.json() == {
        "fajr": "05:04", "sunrise": "06:29", "dohr": "11:34",
        "asr": "14:19", "maghreb": "16:44", "icha": "18:04",
    }


def test_next_prayer_times_endpoint_with_encrypted_page(monkeypatch):
    import datetime as dt

    _serve(monkeypatch, {ISRAEL_SLUG: (200, _page(_encrypt_conf(_sample_conf())))})
    monkeypatch.setattr(
        script, "_now_in_timezone",
        lambda tz: dt.datetime(2026, 12, 16, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=2))),
    )
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/next-prayer-times")
    assert response.status_code == 200
    # At 12:00 local, dohr (11:34) has passed and rolls to tomorrow.
    assert response.json() == {
        "fajr": "05:05", "sunrise": "06:29", "dohr": "11:35",
        "asr": "14:19", "maghreb": "16:44", "icha": "18:04",
    }


def test_calendar_endpoints_with_encrypted_page(monkeypatch):
    _serve(monkeypatch, {ISRAEL_SLUG: (200, _page(_encrypt_conf(_sample_conf())))})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/calendar")
    assert response.status_code == 200
    assert len(response.json()["calendar"]) == 12
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/calendar/12")
    assert response.status_code == 200
    assert response.json()[0] == {
        "fajr": "05:12", "sunrise": "06:36", "dohr": "11:42",
        "asr": "14:27", "maghreb": "16:52", "icha": "18:13",
    }
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/calendar-iqama/12")
    assert response.status_code == 200
    assert response.json()[0] == {
        "fajr": "+20", "dohr": "+10", "asr": "+10", "maghreb": "+7", "icha": "+7",
    }


def test_services_and_announcements_degrade(monkeypatch):
    """The page no longer publishes services flags or announcements."""
    _serve(monkeypatch, {ISRAEL_SLUG: (200, _page(_encrypt_conf(_sample_conf())))})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/services")
    assert response.status_code == 200
    assert response.json() == {
        "womenSpace": None, "janazaPrayer": None, "aidPrayer": None,
        "childrenCourses": None, "adultCourses": None, "ramadanMeal": None,
        "handicapAccessibility": None, "ablutions": None, "parking": None,
    }
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/announcements")
    assert response.status_code == 200
    assert response.json() == []


def test_page_without_payload_keeps_legacy_500(monkeypatch):
    _serve(monkeypatch, {ISRAEL_SLUG: (200, _page(with_payload=False))})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/prayer-times")
    assert response.status_code == 500
    assert response.json()["detail"] == f"Script containing confData not found for {ISRAEL_SLUG}"


def test_corrupt_payload_returns_502(monkeypatch):
    _serve(monkeypatch, {ISRAEL_SLUG: (200, _page("!!!not-base64@@@"))})
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/prayer-times")
    assert response.status_code == 502
    assert "Could not decode the configuration payload" in response.json()["detail"]


def test_payload_key_is_rediscovered_from_page_bundles(monkeypatch):
    """If MAWAQIT rotates the key, the scraper pulls the new one from the
    page's own decoder bundle instead of breaking."""
    alt_key = "Zx9Wq8Pp7Oo6Nn5Mm4Ll3Kk2Jj1Hh0Gg"
    bundle = (
        'var i="Zx9Wq8Pp7Oo6Nn5Mm4Ll3Kk2Jj1Hh0Gg";var s="undefined"==typeof document?null:'
        'document.getElementById("screen-payload");'
    )
    monkeypatch.setattr(script, "_discovered_key", None)
    _serve(
        monkeypatch,
        {
            ISRAEL_SLUG: (200, _page(_encrypt_conf(_sample_conf(), key=alt_key)).replace(
                "</head>", '<script src="/build/3109.test.js"></script></head>'
            )),
            "3109.test": (200, bundle),
        },
    )
    response = client.get(f"{API_ROOT}/{ISRAEL_SLUG}/prayer-times")
    assert response.status_code == 200
    assert response.json()["fajr"] == "05:04"


def test_unknown_mosque_returns_404(monkeypatch):
    _serve(monkeypatch, {"nope": (404, "not found")})
    response = client.get(f"{API_ROOT}/nope/prayer-times")
    assert response.status_code == 404


def test_live_mawaqit_page_decodes():
    """End-to-end against the live page; skips when mawaqit.net is unreachable."""
    try:
        conf = script.fetch_mawaqit(ISRAEL_SLUG)
    except Exception as exc:  # offline CI, network policy, rate limiting...
        pytest.skip(f"live mawaqit.net unreachable: {exc}")
    assert len(conf["calendar"]) == 12
    assert len(conf["iqamaCalendar"]) == 12
    assert all(len(day) == 6 for month in conf["calendar"] for day in month.values())
