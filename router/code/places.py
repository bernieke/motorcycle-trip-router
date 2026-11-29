"""Places along a route (restaurants for lunch, coffee, fuel, ...),
from the Google Places API (New) text search along a route,
with opening hours checked at the time the route passes."""
import datetime
import os

import requests

import analyze
import geo
import quota

# Google's free monthly allowance for Text Search and Place Details
# Enterprise (each): opening hours, rating and website are Enterprise fields
MONTHLY_LIMIT = 1000
KEY = os.environ.get('GOOGLE_API_KEY')
URL = 'https://places.googleapis.com/v1/places:searchText'
DETAILS_URL = 'https://places.googleapis.com/v1/places/'
FIELDS = ','.join('places.' + f for f in (
    'id', 'displayName', 'formattedAddress', 'location', 'primaryType',
    'businessStatus', 'rating', 'userRatingCount', 'priceLevel',
    'regularOpeningHours', 'currentOpeningHours', 'websiteUri',
    'googleMapsUri', 'nationalPhoneNumber'))
WEEK = 7 * 24 * 60
DAY_NAMES = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
             'Saturday', 'Sunday')


def week_minute(day, hour, minute):
    """Minute of the week, Google's day numbering (0 is Sunday)."""
    return (day * 24 + hour) * 60 + minute


def open_at(hours, when):
    """Whether the place is open at `when` (None without opening hours),
    and for how many more minutes."""
    periods = (hours or {}).get('periods')
    if not periods:
        return None, None
    now = week_minute((when.weekday() + 1) % 7, when.hour, when.minute)
    for period in periods:
        start = period['open']
        if 'close' not in period:
            return True, None
        begin = week_minute(start['day'], start.get('hour', 0),
                            start.get('minute', 0))
        close = period['close']
        end = week_minute(close['day'], close.get('hour', 0),
                          close.get('minute', 0))
        if end <= begin:
            end += WEEK
        for shift in (0, WEEK):
            if begin <= now + shift < end:
                return True, end - now - shift
    return False, None


def google(method, url, fields, body=None):
    response = requests.request(method, url, json=body, timeout=60, headers={
        'X-Goog-Api-Key': KEY,
        'X-Goog-FieldMask': fields,
    })
    result = response.json()
    if not response.ok:
        raise RuntimeError(result.get('error', {}).get('message',
                                                       response.text))
    return result


def describe(place, arrive, stop_minutes):
    """A place with its opening hours at the time of arrival."""
    # currentOpeningHours includes holidays and exceptions,
    # but only covers the coming week
    soon = arrive - datetime.datetime.now(arrive.tzinfo) < (
        datetime.timedelta(days=6))
    hours = (place.get('currentOpeningHours') if soon
             else None) or place.get('regularOpeningHours')
    is_open, open_minutes = open_at(hours, arrive)
    descriptions = (place.get('regularOpeningHours') or {}).get(
        'weekdayDescriptions', [])
    day = DAY_NAMES[arrive.weekday()]
    return {
        'name': place['displayName']['text'],
        'place_id': place['id'],
        'type': place.get('primaryType'),
        'status': place.get('businessStatus'),
        'rating': place.get('rating'),
        'ratings': place.get('userRatingCount'),
        'price': place.get('priceLevel'),
        'address': place.get('formattedAddress'),
        'lat': place['location']['latitude'],
        'lon': place['location']['longitude'],
        'arrive': arrive.strftime('%a %Y-%m-%d %H:%M'),
        'open_on_arrival': is_open,
        'open_long_enough': None if is_open is None else bool(
            is_open and (open_minutes is None
                         or open_minutes >= stop_minutes)),
        'hours_that_day': next((d for d in descriptions
                                if d.startswith(day)), None),
        'hours_include_exceptions': bool(
            soon and place.get('currentOpeningHours')),
        'website': place.get('websiteUri'),
        'maps': place.get('googleMapsUri'),
        'phone': place.get('nationalPhoneNumber'),
    }


def find(route, from_km, to_km, query, included_type=None, stop_minutes=0):
    """Places within the route's km range, nearest to the route first,
    with the opening hours for the day and time of arrival."""
    picked = [i for i in range(len(route.coords))
              if from_km * 1000 <= route.dist[i] <= to_km * 1000]
    if len(picked) < 2:
        raise ValueError('that km range is not on the route')
    section = analyze.simplify([route.coords[i] for i in picked], 20)
    body = {
        'textQuery': query,
        'maxResultCount': 20,
        'searchAlongRouteParameters': {
            'polyline': {'encodedPolyline': analyze.encode_polyline(section)},
        },
    }
    if included_type:
        body['includedType'] = included_type
    used = quota.take('places', MONTHLY_LIMIT)
    result = google('POST', URL, FIELDS, body)
    found = []
    for place in result.get('places', []):
        loc = place['location']
        index = min(picked, key=lambda i: geo.distance(
            loc['latitude'], loc['longitude'],
            route.coords[i][1], route.coords[i][0]))
        found.append({
            **describe(place, route.at(index), stop_minutes),
            'route_km': route.km(index),
            'off_route_m': round(geo.distance(
                loc['latitude'], loc['longitude'],
                route.coords[index][1], route.coords[index][0])),
        })
    found.sort(key=lambda p: p['off_route_m'])
    return {
        'places': found,
        'google_places_requests_this_month': f'{used} of {MONTHLY_LIMIT}'
                                             ' free',
    }


def stop(waypoint, arrive):
    """A route's stop (lunch, ...) as it stands now:
    by its Google place id, or else by name near the waypoint."""
    minutes = waypoint.get('stop_minutes') or 0
    if waypoint.get('place_id'):
        quota.take('place-details', MONTHLY_LIMIT)
        place = google('GET', DETAILS_URL + waypoint['place_id'],
                       ','.join(f.split('.', 1)[1]
                                for f in FIELDS.split(',')))
    else:
        quota.take('places', MONTHLY_LIMIT)
        found = google('POST', URL, FIELDS, {
            'textQuery': waypoint['name'],
            'maxResultCount': 1,
            'locationBias': {'circle': {
                'center': {'latitude': waypoint['lat'],
                           'longitude': waypoint['lon']},
                'radius': 300}},
        }).get('places', [])
        if not found:
            return {'waypoint': waypoint['name'],
                    'note': 'not found on Google'}
        place = found[0]
    return {'waypoint': waypoint['name'], 'stop_minutes': minutes,
            **describe(place, arrive, minutes)}
