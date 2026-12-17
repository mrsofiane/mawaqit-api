import requests
from fastapi import HTTPException
from config.redisClient import redisClient
from redis.exceptions import RedisError
from typing import List
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import base64
import json
import re
import time
import models.models as models
from timezonefinder import TimezoneFinder

_payload_key = None
_key_lookup_failed_at = None
KEY_LOOKUP_RETRY_SECONDS = 60
_timezone_finder = TimezoneFinder()


def _decode_screen_payload(b64, key):
    data = base64.b64decode(b64)
    return json.loads(bytes(b ^ data[i % 16] ^ key[i % 32] for i, b in enumerate(data[16:])))


def _find_payload_key(page_html):
    # shortcut: relies on the key being the last 32-char string before the screen-payload lookup in their bundle
    for src in re.findall(r'src="(/build/[^"]+\.js)"', page_html):
        try:
            js = requests.get(f"https://mawaqit.net{src}", timeout=10).text
        except requests.RequestException:
            continue
        anchor = js.find('getElementById("screen-payload")')
        if anchor != -1:
            keys = re.findall(r'"([A-Za-z0-9]{32})"', js[max(0, anchor - 600):anchor])
            return keys[-1].encode() if keys else None
    return None


def _decode_with_key_refresh(b64, page_html, masjid_id):
    global _payload_key, _key_lookup_failed_at
    if _payload_key:
        try:
            return _decode_screen_payload(b64, _payload_key)
        except ValueError:
            pass
    # after a failed lookup, wait before downloading their scripts again
    if _key_lookup_failed_at is None or time.monotonic() - _key_lookup_failed_at > KEY_LOOKUP_RETRY_SECONDS:
        new_key = _find_payload_key(page_html)
        if new_key and new_key != _payload_key:
            try:
                conf_data = _decode_screen_payload(b64, new_key)
                _payload_key = new_key
                return conf_data
            except ValueError:
                pass
        _key_lookup_failed_at = time.monotonic()
    raise HTTPException(status_code=502, detail=f"Could not decode mawaqit data for {masjid_id}")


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

    # mawaqit.net has moved its data between these two pages more than once
    for url in (f"https://mawaqit.net/fr/m/{masjid_id}", f"https://mawaqit.net/fr/{masjid_id}"):
        try:
            r = requests.get(url, timeout=10)
        except requests.RequestException:
            r = None
            continue
        if r.status_code != 200:
            continue
        payload = re.search(r'id="screen-payload">\s*([A-Za-z0-9+/=]+)', r.text)
        if not payload:
            continue
        conf_data = _decode_with_key_refresh(payload.group(1), r.text, masjid_id)
        lat = re.search(r'latitude\s*=\s*(-?[\d.]+)', r.text)
        lng = re.search(r'longitude\s*=\s*(-?[\d.]+)', r.text)
        if lat and lng and "timezone" not in conf_data:
            conf_data["timezone"] = _timezone_finder.timezone_at(lat=float(lat.group(1)), lng=float(lng.group(1)))
        # Store data in Redis if client is initialized
        if redisClient is not None:
            redisClient.set(masjid_id, json.dumps(conf_data), ex=WEEK_IN_SECONDS)
        return conf_data

    if r is not None and r.status_code == 404:
        raise HTTPException(status_code=404, detail=f"{masjid_id} not found")
    if r is not None and r.status_code == 200:
        print("screen-payload not found.")
        raise HTTPException(status_code=500, detail=f"screen-payload not found for {masjid_id}")
    raise HTTPException(status_code=502, detail=f"something went wrong fetching {url}")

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
    if "womenSpace" not in confData:
        raise HTTPException(status_code=503, detail="Mosque services are no longer published by mawaqit.net")
    mosque_services = models.MosqueServices(**confData)
    return mosque_services