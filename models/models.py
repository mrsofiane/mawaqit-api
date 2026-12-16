from pydantic import BaseModel, HttpUrl
from typing import Optional
from datetime import datetime

class PrayerTimes(BaseModel):
    fajr: str
    sunrise: str
    dohr: str
    asr: str
    maghreb: str
    icha: str

class IqamaPrayerTimes(BaseModel):
    fajr: str
    dohr: str
    asr: str
    maghreb: str
    icha: str


class Announcement(BaseModel):
    id: int
    uuid: str
    title: str
    content: Optional[str] = None
    image: Optional[HttpUrl] = None
    video: Optional[HttpUrl] = None
    startDate: Optional[datetime] = None
    endDate: Optional[datetime] = None
    updated: datetime
    duration: Optional[int] = None
    isMobile: bool
    isDesktop: bool

class MosqueServices(BaseModel):
    # Since the December 2026 mawaqit.net redesign the public mosque page no
    # longer publishes the services flags (they were part of the old inline
    # confData). The fields stay in the response for API compatibility but are
    # null until MAWAQIT exposes them again.
    womenSpace: Optional[bool] = None
    janazaPrayer: Optional[bool] = None
    aidPrayer: Optional[bool] = None
    childrenCourses: Optional[bool] = None
    adultCourses: Optional[bool] = None
    ramadanMeal: Optional[bool] = None
    handicapAccessibility: Optional[bool] = None
    ablutions: Optional[bool] = None
    parking: Optional[bool] = None

