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


def test_get_services_unavailable(monkeypatch):
    """Services are no longer in mawaqit's data: clear 503 instead of a crash"""
    import scraping.script as script
    monkeypatch.setattr(script, "fetch_mawaqit", lambda masjid_id: {"calendar": []})
    _apply_settings(monkeypatch, enable_auth=False)
    response = client.get(f"{API_ROOT}/x/services")
    assert response.status_code == 503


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


TEST_KEY = b"k3Yq9vT2mW8xR4pL7nB1cZ6hJ0sD5fGa"


@pytest.fixture(autouse=True)
def _known_payload_key(monkeypatch):
    """Tests start with the key already in memory, as after a first successful fetch"""
    import scraping.script as script
    monkeypatch.setattr(script, "_payload_key", TEST_KEY)
    monkeypatch.setattr(script, "_key_lookup_failed_at", None)


def _screen_payload(data, key=None):
    import base64, json, os
    import scraping.script as script
    key = key or TEST_KEY
    salt = os.urandom(16)
    raw = json.dumps(data).encode()
    body = bytes(b ^ salt[i % 16] ^ key[i % 32] for i, b in enumerate(raw))
    return base64.b64encode(salt + body).decode()


def test_fetch_mawaqit_decodes_payload_and_falls_back_to_second_url(monkeypatch):
    """If the /fr/m/ page has no screen-payload, the /fr/ page is decoded, with the timezone from its coordinates"""
    import types
    import scraping.script as script

    pages = {
        "https://mawaqit.net/fr/m/x": "<html><script>let other = 1;</script></html>",
        "https://mawaqit.net/fr/x": (
            "<script>let longitude = 139.69\n let latitude = 35.68</script>"
            f'<script type="application/octet-stream" id="screen-payload">\n{_screen_payload({"name": "X"})}\n</script>'
        ),
    }
    monkeypatch.setattr(script, "redisClient", None)
    monkeypatch.setattr(script.requests, "get", lambda url, **kw: types.SimpleNamespace(status_code=200, text=pages[url]))
    assert script.fetch_mawaqit("x") == {"name": "X", "timezone": "Asia/Tokyo"}


def test_fetch_mawaqit_connection_error_falls_back_then_502(monkeypatch):
    """A dropped connection tries the other page; if every page fails, a clean 502"""
    import types
    import scraping.script as script
    from fastapi import HTTPException

    page = f'<script id="screen-payload">{_screen_payload({"name": "X"})}</script>'

    def get(url, **kw):
        if "/fr/m/" in url or fail_all:
            raise script.requests.ConnectionError("Connection reset by peer")
        return types.SimpleNamespace(status_code=200, text=page)

    monkeypatch.setattr(script, "redisClient", None)
    monkeypatch.setattr(script.requests, "get", get)
    fail_all = False
    assert script.fetch_mawaqit("x") == {"name": "X"}
    fail_all = True
    with pytest.raises(HTTPException) as e:
        script.fetch_mawaqit("x")
    assert e.value.status_code == 502


@pytest.mark.parametrize("key_in_memory", [None, TEST_KEY], ids=["first-call", "key-rotated"])
def test_fetch_mawaqit_reads_key_from_page_js(monkeypatch, key_in_memory):
    """The key is read from mawaqit's decoder script on first use, and again when it has changed"""
    import types
    import scraping.script as script

    new_key = b"Zz9Yy8Xx7Ww6Vv5Uu4Tt3Ss2Rr1Qq0Pp"
    pages = {
        "https://mawaqit.net/fr/m/x": (
            '<script src="/build/other.js"></script><script src="/build/decoder.js"></script>'
            f'<script id="screen-payload">{_screen_payload({"name": "X"}, new_key)}</script>'
        ),
        "https://mawaqit.net/build/other.js": 'var a="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";',
        "https://mawaqit.net/build/decoder.js": f'var i="{new_key.decode()}";var s=document.getElementById("screen-payload");',
    }
    monkeypatch.setattr(script, "redisClient", None)
    monkeypatch.setattr(script, "_payload_key", key_in_memory)
    monkeypatch.setattr(script.requests, "get", lambda url, **kw: types.SimpleNamespace(status_code=200, text=pages[url]))
    assert script.fetch_mawaqit("x") == {"name": "X"}
    assert script._payload_key == new_key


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


def test_fetch_mawaqit_undecodable_payload_502_without_repeated_lookups(monkeypatch):
    """If no key decodes the payload: 502, and their scripts are not downloaded again right away"""
    import types
    import scraping.script as script
    from fastapi import HTTPException

    unknown_key = b"Zz9Yy8Xx7Ww6Vv5Uu4Tt3Ss2Rr1Qq0Pp"
    pages = {
        "https://mawaqit.net/fr/m/x": (
            '<script src="/build/decoder.js"></script>'
            f'<script id="screen-payload">{_screen_payload({"name": "X"}, unknown_key)}</script>'
        ),
        "https://mawaqit.net/build/decoder.js": f'var i="{TEST_KEY.decode()}";var s=document.getElementById("screen-payload");',
    }
    calls = []

    def get(url, **kw):
        calls.append(url)
        return types.SimpleNamespace(status_code=200, text=pages[url])

    monkeypatch.setattr(script, "redisClient", None)
    monkeypatch.setattr(script, "_payload_key", None)
    monkeypatch.setattr(script.requests, "get", get)
    for _ in range(2):
        with pytest.raises(HTTPException) as e:
            script.fetch_mawaqit("x")
        assert e.value.status_code == 502
    assert calls.count("https://mawaqit.net/build/decoder.js") == 1

