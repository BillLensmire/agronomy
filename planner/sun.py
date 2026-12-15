"""Sunrise for a place and day (NOAA's general solar equations, good to about a minute)."""
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from math import acos, cos, degrees, pi, radians, sin, tan

SUNRISE_OFFSET = timedelta(minutes=-30)  # the quick pick is "half an hour before sunrise"


def sunrise(lat: float, lon: float, day: date, tz) -> time | None:
    """Local clock time of sunrise, or None where the sun does not rise or set that day."""
    g = 2 * pi / 365 * (day.timetuple().tm_yday - 1)
    eqtime = 229.18 * (0.000075 + 0.001868 * cos(g) - 0.032077 * sin(g) - 0.014615 * cos(2 * g) - 0.040849 * sin(2 * g))
    decl = (0.006918 - 0.399912 * cos(g) + 0.070257 * sin(g) - 0.006758 * cos(2 * g) + 0.000907 * sin(2 * g)
            - 0.002697 * cos(3 * g) + 0.00148 * sin(3 * g))
    c = cos(radians(90.833)) / (cos(radians(lat)) * cos(decl)) - tan(radians(lat)) * tan(decl)
    if not -1 <= c <= 1:
        return None
    minutes = 720 - 4 * (lon + degrees(acos(c))) - eqtime
    utc = datetime(day.year, day.month, day.day, tzinfo=dt_timezone.utc) + timedelta(minutes=minutes)
    local = utc.astimezone(tz)
    return local.time().replace(second=0, microsecond=0)


def before_sunrise(lat: float, lon: float, day: date, tz) -> time | None:
    rise = sunrise(lat, lon, day, tz)
    if rise is None:
        return None
    dt = datetime.combine(day, rise) + SUNRISE_OFFSET
    return dt.time()
