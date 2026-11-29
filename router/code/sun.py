"""Solar position (NOAA approximation, good to well under a degree)."""
import datetime
import math

HORIZON = -0.833


def position(when, lat, lon):
    """(elevation, azimuth) in degrees for an aware datetime."""
    utc = when.astimezone(datetime.timezone.utc)
    day = utc.timetuple().tm_yday
    hour = utc.hour + utc.minute / 60 + utc.second / 3600
    g = 2 * math.pi / 365 * (day - 1 + (hour - 12) / 24)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g)
                       - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g)
                       - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g)
            - 0.006758 * math.cos(2 * g) + 0.000907 * math.sin(2 * g)
            - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    true_solar = hour * 60 + eqtime + 4 * lon
    ha = math.radians(true_solar / 4 - 180)
    phi = math.radians(lat)
    cos_zenith = (math.sin(phi) * math.sin(decl)
                  + math.cos(phi) * math.cos(decl) * math.cos(ha))
    zenith = math.acos(max(-1, min(1, cos_zenith)))
    elevation = 90 - math.degrees(zenith)
    azimuth = math.degrees(math.atan2(
        math.sin(ha),
        math.cos(ha) * math.sin(phi) - math.tan(decl) * math.cos(phi))) + 180
    return elevation, azimuth % 360


def rise_set(day, lat, lon, tz):
    """Local sunrise and sunset times for a date, None when absent."""
    start = datetime.datetime.combine(day, datetime.time(0), tz)
    times = [start + datetime.timedelta(minutes=m)
             for m in range(0, 24 * 60 + 1, 5)]
    up = [position(t, lat, lon)[0] > HORIZON for t in times]
    rise = next((times[i] for i in range(1, len(up))
                 if up[i] and not up[i - 1]), None)
    sets = next((times[i] for i in range(1, len(up))
                 if up[i - 1] and not up[i]), None)
    return rise, sets
