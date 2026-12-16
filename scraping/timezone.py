"""
Time zone resolution for a mosque.

Before the December 2026 redesign of mawaqit.net, the mosque configuration
(`confData`) carried an explicit ``timezone`` field.  The new screen-payload
no longer contains it: the browser derives the time zone from the machine the
screen runs on, which a headless API cannot do.

The page still exposes the mosque coordinates (``latitude`` / ``longitude`` in
the inline bootstrap script), so the time zone is resolved offline from the
coordinates with ``timezonefinder`` (no network, no MAWAQIT API involved).
When the configuration does carry a ``timezone`` (older cached payloads, or a
future MAWAQIT fix), it is used as-is.
"""

import logging
from typing import Optional

logger = logging.getLogger("mawaqit.scraping")

_timezone_finder = None


def _get_finder():
    """Lazily instantiate TimezoneFinder (loads its data file on first use)."""
    global _timezone_finder
    if _timezone_finder is None:
        try:
            from timezonefinder import TimezoneFinder
        except ImportError:
            logger.warning(
                "timezonefinder is not installed; cannot resolve the mosque time "
                "zone from its coordinates. Install the requirements.txt "
                "dependency or next-prayer-times will fall back to UTC."
            )
            return None
        _timezone_finder = TimezoneFinder()
    return _timezone_finder


def timezone_from_coordinates(latitude, longitude) -> Optional[str]:
    """Return the IANA time zone name at the given coordinates, or None."""
    try:
        latitude = float(latitude)
        longitude = float(longitude)
    except (TypeError, ValueError):
        logger.info("mosque coordinates missing or unparsable, cannot resolve time zone")
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        logger.info("mosque coordinates out of range, cannot resolve time zone")
        return None
    finder = _get_finder()
    if finder is None:
        return None
    try:
        zone = finder.timezone_at(lat=latitude, lng=longitude)
    except Exception:
        logger.exception("timezonefinder failed for (%s, %s)", latitude, longitude)
        return None
    if zone is None:
        logger.info("no time zone found for coordinates (%s, %s)", latitude, longitude)
    return zone


def resolve_timezone(conf: dict, latitude=None, longitude=None) -> Optional[str]:
    """Resolve the mosque time zone from the configuration or coordinates."""
    zone = conf.get("timezone")
    if isinstance(zone, str) and zone.strip():
        return zone.strip()
    zone = timezone_from_coordinates(latitude, longitude)
    if zone:
        logger.info("time zone resolved from mosque coordinates: %s", zone)
    return zone
