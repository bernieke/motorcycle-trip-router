"""Expected traffic delays along a route, from the Google Routes API:
historical traffic for future departures, live traffic for now."""
import datetime
import os

import requests

import analyze
import geo
import quota

# Google's free monthly allowance for Compute Routes Pro
MONTHLY_LIMIT = 5000
KEY = os.environ.get('GOOGLE_API_KEY')
URL = 'https://routes.googleapis.com/directions/v2:computeRoutes'
FIELDS = ('routes.distanceMeters,routes.legs.distanceMeters,'
          'routes.legs.duration,routes.legs.staticDuration')
SPACING = 1000
POINTS_PER_REQUEST = 26
LEG_POINTS = 5
MIN_DELAY = 60
MIN_RATIO = 1.25
MAX_DEVIATION = 0.1


def seconds(value):
    return float(value.rstrip('s'))


def waypoint(point, via=None):
    result = {'location': {'latLng': {'latitude': point[1],
                                      'longitude': point[0]}}}
    if via is not None:
        result['via'] = via
    return result


def check(points, times):
    """points: [lon, lat] along the route;
    times: datetime per point, or None for live traffic leaving now."""
    picked, dist = analyze.resample(points, SPACING)
    now = datetime.datetime.now().astimezone()
    slow, deviations = [], []
    total_delay = 0
    requests_made = 0
    used = 0
    step = POINTS_PER_REQUEST - 1
    for c in range(0, len(picked) - 1, step):
        chunk = picked[c:c + POINTS_PER_REQUEST]
        if len(chunk) < 2:
            break
        body = {
            'origin': waypoint(points[chunk[0]]),
            'destination': waypoint(points[chunk[-1]]),
            'intermediates': [
                waypoint(points[i], (n + 1) % LEG_POINTS != 0)
                for n, i in enumerate(chunk[1:-1])],
            'travelMode': 'DRIVE',
            'routingPreference': 'TRAFFIC_AWARE_OPTIMAL',
        }
        start = times[chunk[0]] if times else now
        if start > now + datetime.timedelta(minutes=5):
            body['departureTime'] = start.astimezone(
                datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        used = quota.take('routes', MONTHLY_LIMIT)
        response = requests.post(URL, json=body, timeout=60, headers={
            'X-Goog-Api-Key': KEY,
            'X-Goog-FieldMask': FIELDS,
        })
        requests_made += 1
        result = response.json()
        if not response.ok:
            raise RuntimeError(result.get('error', {}).get('message',
                                                           response.text))
        if not result.get('routes'):
            deviations.append({'from_km': round(dist[chunk[0]] / 1000, 1),
                               'to_km': round(dist[chunk[-1]] / 1000, 1),
                               'note': 'Google found no route through '
                                       'these points'})
            continue
        route = result['routes'][0]
        ours = dist[chunk[-1]] - dist[chunk[0]]
        theirs = route.get('distanceMeters', 0)
        if ours and abs(theirs - ours) / ours > MAX_DEVIATION:
            deviations.append({
                'from_km': round(dist[chunk[0]] / 1000, 1),
                'to_km': round(dist[chunk[-1]] / 1000, 1),
                'ours_km': round(ours / 1000, 1),
                'google_km': round(theirs / 1000, 1),
                'note': 'Google takes a different way here: possibly a '
                        'closure, one-way or turn restriction'})
        legs = [chunk[0]] + chunk[LEG_POINTS:-1:LEG_POINTS] + [chunk[-1]]
        for leg, (a, b) in zip(route.get('legs', []), zip(legs, legs[1:])):
            duration = seconds(leg.get('duration', '0s'))
            static = seconds(leg.get('staticDuration', '0s'))
            delay = duration - static
            total_delay += max(0, delay)
            if (
                delay >= MIN_DELAY and static
                and duration / static >= MIN_RATIO
            ):
                section = points[a:b + 1]
                lons = [p[0] for p in section]
                lats = [p[1] for p in section]
                slow.append({
                    'from_km': round(dist[a] / 1000, 1),
                    'to_km': round(dist[b] / 1000, 1),
                    'time': (times[a] if times else now).strftime('%H:%M'),
                    'delay_min': round(delay / 60, 1),
                    'ratio': round(duration / static, 2),
                    'avoid_bbox': [round(v, 5) for v in geo.expand(
                        (min(lons), min(lats), max(lons), max(lats)), 300)],
                })
    return {
        'google_requests': requests_made,
        'google_requests_this_month': f'{used} of {MONTHLY_LIMIT} free',
        'total_delay_min': round(total_delay / 60, 1),
        'slow_sections': slow,
        'deviations': deviations,
    }
