import requests
from fastapi import HTTPException
from config.redisClient import redisClient
from redis.exceptions import RedisError
from typing import List
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import json
import logging
import re
import models.models as models

import scraping.screen_payload as screen_payload
from scraping.timezone import resolve_timezone

logger = logging.getLogger("mawaqit.scraping")

REQUEST_TIMEOUT = 30
# The public mosque page is served to any browser; request it the same way a
# browser does so we get the exact same page a visitor would see.
REQUEST_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr,en;q=0.7",
}

# Base64 payload of a page whose key no longer matches -> try the keys found
# in the page's own JS bundles before giving up (self-healing against key
# rotations). Cached for the lifetime of the process.
_discovered_bundle_key = None


def _fetch_page(url: str):
    return requests.get(url, timeout=REQUEST_TIMEOUT, headers=REQUEST_HEADERS)


def _extract_payload_key(html: str, conf_error: "Exception") -> str:
    """Return a payload key, discovering it from the page bundles if needed."""
    global _discovered_bundle_key
    if _discovered_bundle_key:
        return _discovered_bundle_key
    try:
        bundle_urls = screen_payload.extract_bundle_urls(html)
        for bundle_url in bundle_urls:
            if not bundle_url.startswith("http"):
                bundle_url = "https://mawaqit.net" + bundle_url
            r = requests.get(bundle_url, timeout=REQUEST_TIMEOUT, headers=REQUEST_HEADERS)
            if r.status_code != 200:
                continue
            key = screen_payload.extract_key_from_bundle(r.text)
            if key:
                logger.info("screen-payload key discovered in bundle %s", bundle_url)
                _discovered_bundle_key = key
                return key
    except requests.RequestException as exc:
        logger.warning("could not fetch JS bundles to discover payload key: %s", exc)
    raise conf_error


def _parse_page(masjid_id: str, url: str, html: str) -> dict:
    """Parse a mosque page into the configuration dict.

    Raises ScreenPayloadNotFound when the page has no screen-payload element so
    that fetch_mawaqit can fall back to the next candidate URL (historical
    behaviour), and HTTPException 502 when a found payload cannot be decoded.
    """
    legacy_conf = None
    payload_text = ""
    try:
        payload_text = screen_payload.find_screen_payload(html)
    except screen_payload.ScreenPayloadNotFound:
        legacy_conf = screen_payload.find_legacy_conf_data(html)
        if legacy_conf is None:
            logger.warning("no screen-payload element found on %s for %s", url, masjid_id)
            raise screen_payload.ScreenPayloadNotFound(f"no payload on {url}")

    if legacy_conf is not None:
        conf = legacy_conf
        key_source = "legacy inline confData"
    else:
        try:
            conf = screen_payload.decode_screen_payload(payload_text)
            key_source = "bundled default key"
        except screen_payload.ScreenPayloadDecodeError as exc:
            logger.warning(
                "screen-payload decode with default key failed for %s: %s; "
                "trying keys from the page JS bundles", masjid_id, exc,
            )
            fallback_error = HTTPException(
                status_code=502,
                detail=(
                    f"Could not decode the configuration payload for {masjid_id}: {exc}"
                ),
            )
            key = _extract_payload_key(html, fallback_error)
            try:
                conf = screen_payload.decode_screen_payload(payload_text, key=key)
                key_source = "key discovered in page bundles"
            except screen_payload.ScreenPayloadDecodeError as exc2:
                logger.error("screen-payload decode failed for %s: %s", masjid_id, exc2)
                raise fallback_error

    page_vars = screen_payload.extract_inline_vars(html)
    latitude = page_vars.get("latitude")
    longitude = page_vars.get("longitude")
    # The new payload no longer carries the fields the old inline confData had.
    # Re-attach what the page exposes so consumers of the raw payload and of
    # "next prayer times" keep working.
    enrichments = {
        "timezone": resolve_timezone(conf, latitude, longitude),
        "latitude": latitude,
        "longitude": longitude,
        "locale": page_vars.get("locale"),
        "mosqueId": page_vars.get("mosqueId"),
        "lastUpdated": page_vars.get("lastUpdated"),
        "uuid": screen_payload.extract_mosque_uuid(html),
        "name": screen_payload.extract_mosque_name(html),
        "slug": masjid_id,
    }
    for field, value in enrichments.items():
        if value is not None and value != "":
            conf.setdefault(field, value)

    logger.info(
        "parsed mawaqit page %s for %s (payload %d bytes, %d config fields, key: %s, timezone: %s)",
        url, masjid_id, len(payload_text or ""), len(conf), key_source, conf.get("timezone"),
    )
    return conf


def fetch_mawaqit(masjid_id:str):
    WEEK_IN_SECONDS = 604800
    retrieved_data = None

    # Check if Redis client is initialized
    if redisClient is not None:
        try:
            retrieved_data = redisClient.get(masjid_id)
        except RedisError:
            print("Error when reading from cache")

        if retrieved_data:
            return json.loads(retrieved_data)

    # mawaqit.net has moved confData between these two pages more than once
    last_response = None
    payload_missing = []
    for url in (f"https://mawaqit.net/fr/m/{masjid_id}", f"https://mawaqit.net/fr/{masjid_id}"):
        try:
            r = _fetch_page(url)
        except requests.RequestException as exc:
            logger.error("error fetching %s for %s: %s", url, masjid_id, exc)
            raise HTTPException(status_code=502, detail=f"something went wrong fetching {url}")
        last_response = r
        if r.status_code != 200:
            continue
        try:
            conf_data = _parse_page(masjid_id, url, r.text)
        except screen_payload.ScreenPayloadNotFound:
            payload_missing.append(url)
            continue
        # Store data in Redis if client is initialized
        if redisClient is not None:
            redisClient.set(masjid_id, json.dumps(conf_data), ex=WEEK_IN_SECONDS)
        return conf_data

    if last_response is not None and last_response.status_code == 404:
        raise HTTPException(status_code=404, detail=f"{masjid_id} not found")
    if payload_missing:
        logger.error(
            "no configuration payload found on any mawaqit.net page for %s "
            "(tried: %s)", masjid_id, ", ".join(payload_missing),
        )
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
