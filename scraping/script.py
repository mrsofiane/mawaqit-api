import requests
from fastapi import HTTPException
from config.redisClient import redisClient
from redis.exceptions import RedisError
from typing import List
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import base64
import json
import logging
import re
import models.models as models

logger = logging.getLogger("mawaqit.scraping")

REQUEST_TIMEOUT = 30
# The public mosque page is served to any browser; request it like one so the
# page we parse is exactly what a visitor gets.
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr,en;q=0.7",
}

# --- mawaqit.net page format (December 2026) --------------------------------
#
# The mosque configuration is embedded as an encrypted blob:
#
#   <script type="application/octet-stream" id="screen-payload">BASE64</script>
#
# The frontend decodes it (webpack chunk /build/3109.*.js) into
# window.confData: base64-decode the text, drop the first 16 bytes (a salt),
# then XOR every following byte with salt[(i-16) % 16] and key[(i-16) % 32],
# where the 32-character key is embedded in the bundle next to the decoder.
# The result is the JSON configuration (calendar, iqamaCalendar, jumua, ...).
# The payload is identical on every language variant of the page.
#
# The old inline `var confData = {...}` is kept as a fallback in case
# mawaqit.net ever reverts.
PAYLOAD_KEY = "k3Yq9vT2mW8xR4pL7nB1cZ6hJ0sD5fGa"  # observed 2026-12-16

_SALT_LEN = 16
_SCREEN_PAYLOAD_RE = re.compile(
    r'<script[^>]*id="screen-payload"[^>]*>(.*?)</script>', re.DOTALL | re.IGNORECASE
)
_LEGACY_CONFDATA_RE = re.compile(r"(?:var|let)\s+confData\s*=\s*(\{.*?\})\s*;", re.DOTALL)
_INLINE_VAR_RE = re.compile(r"\blet\s+(\w+)\s*=\s*([^;\n]+)")
_OG_TITLE_RE = re.compile(
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']*)["\']', re.IGNORECASE
)
_MOSQUE_UUID_RE = re.compile(r"/api/2\.0/mosque/([0-9a-fA-F-]{36})/")
_BUNDLE_SRC_RE = re.compile(r'<script[^>]+src="(/build/[^"]+\.js)"')
_BUNDLE_KEY_RE = re.compile(r'"([A-Za-z0-9]{32})"')
_BUNDLE_ANCHOR = 'getElementById("screen-payload")'


class _NoPayload(Exception):
    """The page carries neither an encrypted screen-payload nor a legacy confData."""


def _decode_screen_payload(text: str, key: str = PAYLOAD_KEY) -> dict:
    """Python port of the frontend decoder (see the comment above)."""
    blob = base64.b64decode(text.strip())
    if len(blob) <= _SALT_LEN:
        raise ValueError(f"payload too short ({len(blob)} bytes)")
    key_bytes = key.encode()
    plain = bytearray()
    for i in range(_SALT_LEN, len(blob)):
        o = i - _SALT_LEN
        plain.append(blob[i] ^ blob[o % _SALT_LEN] ^ key_bytes[o % len(key_bytes)])
    conf = json.loads(plain.decode("utf-8"))
    if not isinstance(conf, dict):
        raise ValueError("decoded payload is not a JSON object")
    return conf


_discovered_key = None


def _payload_key(html: str, error: HTTPException) -> str:
    """Recover the payload key from the page's own JS bundles: the decoder
    bundle embeds it right next to the screen-payload anchor. This guards
    against MAWAQIT rotating the key without notice."""
    global _discovered_key
    if _discovered_key:
        return _discovered_key
    for src in _BUNDLE_SRC_RE.findall(html)[:12]:
        try:
            bundle_url = src if src.startswith("http") else "https://mawaqit.net" + src
            r = requests.get(bundle_url, timeout=10, headers=REQUEST_HEADERS)
            if r.status_code != 200:
                continue
            anchor = r.text.find(_BUNDLE_ANCHOR)
            if anchor == -1:
                continue
            matches = _BUNDLE_KEY_RE.findall(r.text[max(0, anchor - 600):anchor])
            if matches:
                _discovered_key = matches[-1]
                logger.info("screen-payload key discovered in bundle %s", src)
                return _discovered_key
        except requests.RequestException:
            continue
    raise error


_tzfinder = None


def _resolve_timezone(conf: dict, page_vars: dict):
    """The new payload no longer carries `timezone`; the browser would simply
    use the screen's own clock. Resolve the mosque timezone offline from the
    coordinates embedded next to the payload instead."""
    zone = conf.get("timezone")
    if isinstance(zone, str) and zone.strip():
        return zone.strip()
    latitude, longitude = page_vars.get("latitude"), page_vars.get("longitude")
    if latitude is None or longitude is None:
        return None
    global _tzfinder
    try:
        if _tzfinder is None:
            from timezonefinder import TimezoneFinder
            _tzfinder = TimezoneFinder()
        return _tzfinder.timezone_at(lat=float(latitude), lng=float(longitude))
    except ImportError:
        logger.warning("timezonefinder is not installed; using UTC for next-prayer-times")
    except (TypeError, ValueError):
        logger.info("invalid mosque coordinates (%r, %r); using UTC", latitude, longitude)
    except Exception:
        logger.exception("timezone lookup failed; using UTC")
    return None


def _inline_vars(html: str) -> dict:
    """The bootstrap script next to the payload: coordinates, locale, mosqueId."""
    out = {}
    for name, value in _INLINE_VAR_RE.findall(html):
        out.setdefault(name, value.strip().strip("'"))
    return out


def _parse_page(masjid_id: str, url: str, html: str) -> dict:
    conf = None
    match = _SCREEN_PAYLOAD_RE.search(html)
    if match:
        try:
            conf = _decode_screen_payload(match.group(1))
            logger.info("screen-payload decoded with the bundled key")
        except Exception as exc:
            logger.warning("payload decode with the default key failed for %s: %s", masjid_id, exc)
            error = HTTPException(
                status_code=502,
                detail=f"Could not decode the configuration payload for {masjid_id}: {exc}",
            )
            key = _payload_key(html, error)  # raises `error` when unrecoverable
            try:
                conf = _decode_screen_payload(match.group(1), key=key)
                logger.info("screen-payload decoded with the key discovered from the page bundles")
            except Exception as exc2:
                logger.error("payload decode failed for %s: %s", masjid_id, exc2)
                raise error
    else:
        legacy = _LEGACY_CONFDATA_RE.search(html)
        if legacy:
            try:
                parsed = json.loads(legacy.group(1))
                if isinstance(parsed, dict):
                    conf = parsed
                    logger.info("legacy plain confData found on %s", url)
            except json.JSONDecodeError:
                pass
        if conf is None:
            # mawaqit.net has moved confData between pages more than once;
            # let the caller try the next URL before giving up.
            logger.warning("no screen-payload element on %s", url)
            raise _NoPayload(url)

    # The old inline confData also carried metadata that is no longer part of
    # the payload; re-attach what the page still exposes (additive only).
    page_vars = _inline_vars(html)
    uuid_match = _MOSQUE_UUID_RE.search(html)
    name_match = _OG_TITLE_RE.search(html)
    for field, value in {
        "timezone": _resolve_timezone(conf, page_vars),
        "latitude": page_vars.get("latitude"),
        "longitude": page_vars.get("longitude"),
        "locale": page_vars.get("locale"),
        "mosqueId": page_vars.get("mosqueId"),
        "lastUpdated": page_vars.get("lastUpdated"),
        "uuid": uuid_match.group(1).lower() if uuid_match else None,
        "name": name_match.group(1).strip() if name_match else None,
        "slug": masjid_id,
    }.items():
        if value:
            conf.setdefault(field, value)

    logger.info(
        "parsed %s for %s (%d config fields, timezone=%s)",
        url, masjid_id, len(conf), conf.get("timezone"),
    )
    return conf


def fetch_mawaqit(masjid_id: str):
    WEEK_IN_SECONDS = 604800

    # Check if Redis client is initialized
    if redisClient is not None:
        try:
            retrieved_data = redisClient.get(masjid_id)
        except RedisError:
            print("Error when reading from cache")
            retrieved_data = None
        if retrieved_data:
            return json.loads(retrieved_data)

    last_response = None
    payload_missing = []
    for url in (f"https://mawaqit.net/fr/m/{masjid_id}", f"https://mawaqit.net/fr/{masjid_id}"):
        try:
            r = requests.get(url, timeout=REQUEST_TIMEOUT, headers=REQUEST_HEADERS)
        except requests.RequestException as exc:
            logger.error("error fetching %s: %s", url, exc)
            raise HTTPException(status_code=502, detail=f"something went wrong fetching {url}")
        last_response = r
        if r.status_code != 200:
            continue
        try:
            conf_data = _parse_page(masjid_id, url, r.text)
        except _NoPayload:
            payload_missing.append(url)
            continue
        # Store data in Redis if client is initialized
        if redisClient is not None:
            redisClient.set(masjid_id, json.dumps(conf_data), ex=WEEK_IN_SECONDS)
        return conf_data

    if last_response is not None and last_response.status_code == 404:
        raise HTTPException(status_code=404, detail=f"{masjid_id} not found")
    if payload_missing:
        logger.error("no configuration found for %s on: %s", masjid_id, ", ".join(payload_missing))
        raise HTTPException(status_code=500, detail=f"Script containing confData not found for {masjid_id}")
    status = last_response.status_code if last_response is not None else "no response"
    raise HTTPException(status_code=502, detail=f"something went wrong fetching {url} (status {status})")

def _now_in_timezone(timezone_name):
    try:
        tz = ZoneInfo(timezone_name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    return datetime.now(tz)

def _calendar_day(confData, date, masjid_id):
    day = confData["calendar"][date.month - 1].get(str(date.day))
    if not day or len(day) < 6:
        raise HTTPException(status_code=502, detail=f"No prayer times for {date:%Y-%m-%d} in {masjid_id} calendar")
    return models.PrayerTimes(fajr=day[0], sunrise=day[1], dohr=day[2], asr=day[3], maghreb=day[4], icha=day[5]).model_dump()

def get_prayer_times_of_the_day(masjid_id):
    confData = fetch_mawaqit(masjid_id)
    return _calendar_day(confData, _now_in_timezone(confData.get("timezone")), masjid_id)

def get_next_prayer_times_of_the_day(masjid_id):
    confData = fetch_mawaqit(masjid_id)
    now = _now_in_timezone(confData.get("timezone"))
    today = _calendar_day(confData, now, masjid_id)
    tomorrow = _calendar_day(confData, now + timedelta(days=1), masjid_id)
    hhmm = now.strftime("%H:%M")
    return {name: time if time >= hhmm else tomorrow[name] for name, time in today.items()}

def get_calendar(masjid_id):
    confData = fetch_mawaqit(masjid_id)
    return confData["calendar"]

def get_month(masjid_id, month_number):
    if month_number < 1 or month_number > 12:
        raise HTTPException(status_code=400, detail=f"Month number should be between 1 and 12")
    confData = fetch_mawaqit(masjid_id)
    month = confData["calendar"][month_number - 1]
    prayer_times_list = [
        models.PrayerTimes( 
            fajr=prayer[0],
            sunrise=prayer[1],
            dohr=prayer[2],
            asr=prayer[3],
            maghreb=prayer[4],
            icha=prayer[5]
        )
        for prayer in month.values()
    ]
    return prayer_times_list

def get_month_iqama(masjid_id, month_number):
    if month_number < 1 or month_number > 12:
        raise HTTPException(status_code=400, detail=f"Month number should be between 1 and 12")
    confData = fetch_mawaqit(masjid_id)
    month = confData["iqamaCalendar"][month_number - 1]
    iqama_times_list = [
        models.IqamaPrayerTimes( 
            fajr=iqama[0],
            dohr=iqama[1],
            asr=iqama[2],
            maghreb=iqama[3],
            icha=iqama[4]
        )
        for iqama in month.values()
    ]

    return iqama_times_list

def get_announcements(masjid_id: int) -> List[models.Announcement]:
    confData = fetch_mawaqit(masjid_id)
    announcements = confData.get("announcements", [])
    return [models.Announcement(**a) for a in announcements]

def get_services(masjid_id: int) -> models.MosqueServices:
    confData = fetch_mawaqit(masjid_id)
    mosque_services = models.MosqueServices(**confData)
    return mosque_services
