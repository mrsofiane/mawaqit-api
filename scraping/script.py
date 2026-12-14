import requests
from fastapi import HTTPException
from config.redisClient import redisClient
from redis.exceptions import RedisError
from typing import List
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import json
import re
import models.models as models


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

    searchString = r'(?:var|let)\s+confData\s*=\s*(.*?);'
    # mawaqit.net has moved confData between these two pages more than once
    for url in (f"https://mawaqit.net/fr/m/{masjid_id}", f"https://mawaqit.net/fr/{masjid_id}"):
        r = requests.get(url)
        if r.status_code != 200:
            continue
        mawaqit = re.search(searchString, r.text, re.DOTALL)
        if not mawaqit:
            continue
        conf_data = json.loads(mawaqit.group(1))
        # Store data in Redis if client is initialized
        if redisClient is not None:
            redisClient.set(masjid_id, json.dumps(conf_data), ex=WEEK_IN_SECONDS)
        return conf_data

    if r.status_code == 404:
        raise HTTPException(status_code=404, detail=f"{masjid_id} not found")
    if r.status_code == 200:
        print("Script containing confData not found.")
        raise HTTPException(status_code=500, detail=f"Script containing confData not found for {masjid_id}")
    raise HTTPException(status_code=502, detail=f"something went wrong fetching {url}")

def _now_in_timezone(timezone_name):
    try:
        tz = ZoneInfo(timezone_name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        tz = ZoneInfo("UTC")
    return datetime.now(tz)

def get_prayer_times_of_the_day(masjid_id):
    confData = fetch_mawaqit(masjid_id)
    today = _now_in_timezone(confData.get("timezone"))
    day = confData["calendar"][today.month - 1].get(str(today.day))
    if not day or len(day) < 6:
        raise HTTPException(status_code=502, detail=f"No prayer times for today in {masjid_id} calendar")
    prayer_time = models.PrayerTimes(fajr=day[0], sunrise=day[1], dohr=day[2], asr=day[3], maghreb=day[4], icha=day[5])
    prayer_dict = prayer_time.model_dump()
    return prayer_dict

def get_next_day_prayers(confData):
    next_month = int((datetime.today() + timedelta(+1)).strftime('%m')) - 1
    next_day = (datetime.today() + timedelta(+1)).strftime('%-d')
    calendar = confData["calendar"]
    monthly_times = calendar[next_month]
    next_day_times = monthly_times[next_day]
    return models.PrayerTimes(
        fajr=next_day_times[0],
        sunrise=next_day_times[1],
        dohr=next_day_times[2],
        asr=next_day_times[3],
        maghreb=next_day_times[4],
        icha=next_day_times[5],
    )

def get_next_prayer_times_of_the_day(masjid_id):
    now = datetime.now().strftime("%H:%M")
    confData = fetch_mawaqit(masjid_id)
    times = confData["times"]
    next_day_prayer_time = get_next_day_prayers(confData)
    next_day_prayer_time = dict(next_day_prayer_time)
    sunrise = confData["shuruq"]
    prayer_time = models.PrayerTimes(fajr=times[0], sunrise=sunrise, dohr=times[1], asr=times[2], maghreb=times[3], icha=times[4])
    prayer_time = dict(prayer_time)
    for n, value in prayer_time.items():
        if value < now:
            prayer_time[n] = next_day_prayer_time[n]
        else: value
    #prayer_dict = prayer_time.model_dump()
    return prayer_time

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