"""Offline tests for the screen-payload parsing introduced after the
December 2026 mawaqit.net redesign.

The fixtures are real mosque pages downloaded from mawaqit.net, so these tests
regress against the actual production layout, not an idealised one.
"""

from pathlib import Path

import pytest

import scraping.screen_payload as sp

FIXTURES = Path(__file__).parent / "fixtures"

ISRAEL_PAGE = FIXTURES / "othman-bin-affan-mosque-kfar-kana-6216041-israel.html"
FRANCE_PAGE = FIXTURES / "assalam-argenteuil.html"
EN_PAGE = FIXTURES / "othman-bin-affan-en.html"
NO_PAYLOAD_PAGE = FIXTURES / "malformed_no_payload.html"
CORRUPT_PAGE = FIXTURES / "corrupt_payload.html"
BUNDLE = FIXTURES / "bundles" / "3109.2d6e10ef.js"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_find_screen_payload_real_page():
    payload = sp.find_screen_payload(_read(ISRAEL_PAGE))
    assert len(payload) > 1000
    # The payload is base64-ish text, not JSON.
    assert not payload.startswith("{")


def test_find_screen_payload_missing_raises():
    with pytest.raises(sp.ScreenPayloadNotFound):
        sp.find_screen_payload(_read(NO_PAYLOAD_PAGE))


def test_decode_real_payload_israel():
    conf = sp.decode_screen_payload(sp.find_screen_payload(_read(ISRAEL_PAGE)))
    # The fields every API endpoint relies on.
    assert len(conf["calendar"]) == 12
    assert len(conf["iqamaCalendar"]) == 12
    assert conf["jumua"] == "11:35"
    assert isinstance(conf["temperatureEnabled"], bool)
    # A day row is [fajr, sunrise, dohr, asr, maghreb, icha]
    assert len(conf["calendar"][11]["16"]) == 6
    assert conf["calendar"][11]["16"] == ["05:04", "06:29", "11:34", "14:19", "16:44", "18:04"]
    # Iqama offsets are minutes after the adhan, as on the mosque page.
    assert conf["iqamaCalendar"][11]["16"] == ["+20", "+10", "+10", "+7", "+7"]


def test_decode_real_payload_france():
    conf = sp.decode_screen_payload(sp.find_screen_payload(_read(FRANCE_PAGE)))
    assert len(conf["calendar"]) == 12
    assert conf["jumua"] == "12:30"


def test_decode_is_language_independent():
    fr = sp.decode_screen_payload(sp.find_screen_payload(_read(ISRAEL_PAGE)))
    en = sp.decode_screen_payload(sp.find_screen_payload(_read(EN_PAGE)))
    assert fr["calendar"] == en["calendar"]


def test_decode_corrupt_payload_raises():
    with pytest.raises(sp.ScreenPayloadDecodeError):
        sp.decode_screen_payload(sp.find_screen_payload(_read(CORRUPT_PAGE)))


def test_decode_truncated_payload_raises():
    conf = sp.decode_screen_payload(sp.find_screen_payload(_read(ISRAEL_PAGE)))
    raw = sp.find_screen_payload(_read(ISRAEL_PAGE))
    with pytest.raises(sp.ScreenPayloadDecodeError):
        sp.decode_screen_payload(raw[: len(raw) // 2])
    assert conf  # sanity: the full payload decodes fine


def test_decode_empty_payload_raises():
    with pytest.raises(sp.ScreenPayloadDecodeError):
        sp.decode_screen_payload("")
    with pytest.raises(sp.ScreenPayloadDecodeError):
        sp.decode_screen_payload("AAAAAAAAAAAAAAAAAAAAAA==")  # 16 zero bytes: salt only


def test_extract_key_from_real_bundle():
    key = sp.extract_key_from_bundle(_read(BUNDLE))
    assert key == sp.DEFAULT_PAYLOAD_KEY


def test_extract_key_from_synthetic_bundle():
    bundle = (
        'var e="AAAAAAAAAAAAAAAAnoanchorhere";'
        'var i="k3Yq9vT2mW8xR4pL7nB1cZ6hJ0sD5fGa";var s="undefined"==typeof document?null:'
        'document.getElementById("screen-payload");'
    )
    assert sp.extract_key_from_bundle(bundle) == sp.DEFAULT_PAYLOAD_KEY


def test_extract_key_returns_none_without_anchor():
    assert sp.extract_key_from_bundle('var i="k3Yq9vT2mW8xR4pL7nB1cZ6hJ0sD5fGa";') is None


def test_decodes_identically_with_extracted_key():
    payload = sp.find_screen_payload(_read(ISRAEL_PAGE))
    key = sp.extract_key_from_bundle(_read(BUNDLE))
    assert sp.decode_screen_payload(payload, key=key) == sp.decode_screen_payload(payload)


def test_extract_inline_vars():
    html = _read(ISRAEL_PAGE)
    page_vars = sp.extract_inline_vars(html)
    assert page_vars["latitude"] == "32.750474"
    assert page_vars["longitude"] == "35.3400398"
    assert page_vars["locale"] == "fr-IL"
    assert page_vars["mosqueId"] == "47153"


def test_extract_mosque_uuid():
    html = _read(ISRAEL_PAGE)
    assert sp.extract_mosque_uuid(html) == "956311ab-0bcf-4b85-9625-11870f157ddc"


def test_extract_mosque_name():
    html = _read(ISRAEL_PAGE)
    assert sp.extract_mosque_name(html) == "مسجد عثمان بن عفان"


def test_extract_bundle_urls():
    urls = sp.extract_bundle_urls(_read(ISRAEL_PAGE))
    assert "/build/runtime.6056f1c3.js" in urls
    assert "/build/mosque-mosque.996baeb6.js" in urls
    assert len(urls) == len(set(urls))


def test_timezone_from_coordinates():
    tf = pytest.importorskip("timezonefinder")
    from scraping.timezone import timezone_from_coordinates

    assert timezone_from_coordinates("32.750474", "35.3400398") == "Asia/Jerusalem"
    assert timezone_from_coordinates("48.933664733676", "2.2306108474731") == "Europe/Paris"
    assert timezone_from_coordinates(None, None) is None
    assert timezone_from_coordinates("not-a-number", "0") is None
    assert timezone_from_coordinates("100", "0") is None


def test_resolve_timezone_prefers_configured_timezone():
    from scraping.timezone import resolve_timezone

    assert resolve_timezone({"timezone": "Europe/Paris"}, "1", "2") == "Europe/Paris"
