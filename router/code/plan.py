"""Turning a plan request into GraphHopper requests."""
import datetime
import math
import os
import zoneinfo

from timezonefinder import TimezoneFinder

import analyze
import geo

# Priority factors (< 1 avoids), turn penalties (seconds) and other knobs.
# Every key can be overridden per request through `prefs`.
PREFS = {
    # Restricted roads, only ridden in a request's allow areas:
    # motorways (when AVOID_MOTORWAYS), roads with a speed limit above
    # max_speed,
    # and trunk roads (expressways, national highways)
    'motorway': 0 if os.environ.get('AVOID_MOTORWAYS',
                                    'true') == 'true' else 1,
    'max_speed': int(os.environ.get('MAX_SPEED', 90)),
    'trunk': 0.05,
    'prefer_max_speed': int(os.environ.get('PREFER_MAX_SPEED', 70)),
    'fast': 0.8,            # roads with a speed limit above prefer_max_speed
    'fifty': 0.6,           # roads with a limit below 55 km/h
    'primary': 0.7,         # primary roads (busy N-roads)
    'minor': 0.5,           # residential and service roads
    'unclassified': 0.65,   # small numberless roads, often narrow
    'unpaved': 0.02,        # unpaved roads and tracks, offroad 'avoid'
    'offroad': 1.5,         # unpaved roads and tracks, offroad 'prefer'
    'city': 0.3,           # urban_density CITY
    'residential': 0.6,     # urban_density RESIDENTIAL
    'rush': 0.3,            # busier urban roads during rush hours
    'sweep': 0.12,          # weight of smooth curves (0..0.2)
    'scenic': 0.12,         # weight of the scenic score (0..0.2)
    'hills': 0.06,          # weight of relief (0..0.1)
    'sharp': 0.8,           # edges with sharp bends away from junctions
    'signals': 0.7,         # edges with traffic signals away from junctions
    'red_light': 90,        # arriving at traffic signals
    'busy_cross': 240,      # crossing a busier road without signals
    'busy_yield': 60,       # turning onto a busier road without signals
    'yield': 25,            # yielding to an equal road, roundabouts
    'turn': 25,             # turning 60-120 degrees
    'hairpin': 45,          # turning more than 120 degrees
    'distance_influence': 15,
    'avoid': 0.1,           # priority inside avoid areas
}
OFFROAD = ('avoid', 'allow', 'prefer')
# Around the route's hard points, town penalties don't apply:
# a destination in a city shouldn't be approached the long way round.
ENDPOINT_RADIUS = 3000
# The corridor around each leg that the graph has to cover,
# sampled every CORRIDOR_STEP meters
CORRIDOR_MIN = 15000
CORRIDOR_MAX = 40000
CORRIDOR_STEP = 10000
# Land within ROUTE_ROOM of a planned route has to be in the graph too,
# so the route isn't squeezed against the edge of the graph;
# sampled every ROUTE_STEP meters along the route
ROUTE_ROOM = 10000
ROUTE_STEP = 5000
RUSH = (((7, 0), (9, 30)), ((15, 30), (19, 0)))
# Restricted stretches closer together than this count as one
RESTRICTED_GAP = 500
# The allow areas offered for a restricted stretch: a box this much
# around every piece of at most ALLOW_PIECE meters of it
ALLOW_MARGIN = 300
ALLOW_PIECE = 5000
# With these rules round trips come out about a third longer than asked
ROUND_TRIP_SCALE = 0.75
DETAILS = [
    'edge_id', 'jstop', 'signals', 'sweep', 'sharp', 'scenic', 'max_speed',
    'be_region', 'road_class', 'urban_density', 'roundabout', 'street_name',
    'street_ref', 'time', 'distance',
]
timezones = TimezoneFinder()


def local_time(value, lat, lon):
    """A departure from (lat, lon): an ISO time without timezone,
    in that place's time on that date, or "now" (the default)."""
    zone = zoneinfo.ZoneInfo(timezones.timezone_at(lat=lat, lng=lon)
                             or 'UTC')
    if not value or value == 'now':
        return datetime.datetime.now(zone)
    parsed = datetime.datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        raise ValueError('depart is the local time at the start, '
                         'without a timezone')
    return parsed.replace(tzinfo=zone)


def in_rush(start, minutes):
    """True if the ride overlaps weekday rush hours."""
    t = start
    end = start + datetime.timedelta(minutes=minutes)
    while t <= end:
        if t.weekday() < 5 and any(
                datetime.time(*a) <= t.time() <= datetime.time(*b)
                for a, b in RUSH):
            return True
        t += datetime.timedelta(minutes=10)
    return False


def circle(point, radius):
    kx = 111320 * math.cos(math.radians(point['lat']))
    ring = [[point['lon'] + radius * math.cos(a) / kx,
             point['lat'] + radius * math.sin(a) / 110540]
            for a in (2 * math.pi * k / 16 for k in range(16))]
    return {'type': 'Polygon', 'coordinates': [ring + [ring[0]]]}


def area_geometry(area):
    if 'bbox' in area:
        return geo.box_polygon(area['bbox'])
    return area.get('geometry', area)


def restricted_rules(p, allow):
    """allow: areas where restricted roads may be ridden,
    True for everywhere."""
    if allow is True:
        return []
    guard = ''
    if allow:
        guard = '!(' + ' || '.join(f'in_allow{i}'
                                   for i in range(len(allow))) + ') && '
    return [
        {'if': f'{guard}road_class == MOTORWAY',
         'multiply_by': str(p['motorway'])},
        {'else_if': f'{guard}max_speed > {p["max_speed"]}'
                    ' && max_speed < 1000',
         'multiply_by': '0'},
        {'else_if': f'{guard}road_class == TRUNK',
         'multiply_by': str(p['trunk'])},
    ]


def custom_model(prefs, rush, avoid, offroad, points, allow=None):
    p = prefs
    unpaved = '(' + ' || '.join(f'surface == {s}' for s in (
        'GRASS', 'GRAVEL', 'SAND', 'DIRT', 'GROUND', 'UNPAVED',
        'COMPACTED')) + ' || road_class == TRACK)'
    if offroad == 'avoid':
        offroad_rules = [
            {'if': 'track_type.ordinal() > 1', 'multiply_by': '0'},
            {'else_if': unpaved, 'multiply_by': str(p['unpaved'])},
        ]
    else:
        # The Walloon forest code only allows motor vehicles
        # on paved roads in forests, whatever OSM's access tags say.
        offroad_rules = [
            {'if': f'be_region == WALLONIA && forest >= 8 && {unpaved}',
             'multiply_by': '0'},
            {'else_if': 'track_type.ordinal() > 4',
             'multiply_by': '0.3' if offroad == 'allow' else '0.5'},
        ]
        if offroad == 'prefer':
            offroad_rules.append({'else_if': unpaved,
                                  'multiply_by': str(p['offroad'])})
    areas = []
    for i, point in enumerate(points):
        areas.append((f'end{i}', circle(point, ENDPOINT_RADIUS)))
    away = '!(' + ' || '.join(f'in_end{i}' for i in range(len(points))) + ')'
    # Belgian roads without a maxspeed tag: legal default per region,
    # 90 rural in Wallonia, 70 rural in Flanders and Brussels,
    # 50 or 30 in built-up areas.
    fast = f'(max_speed > {p["prefer_max_speed"]} && max_speed < 1000)'
    if p['prefer_max_speed'] < 90:
        fast += (' || (max_speed > 1000 && be_region == WALLONIA'
                 ' && urban_density == RURAL)')
    for i, area in enumerate(allow if isinstance(allow, list) else []):
        areas.append((f'allow{i}', area_geometry(area)))
    priority = offroad_rules + restricted_rules(p, allow) + [
        {'if': fast, 'multiply_by': str(p['fast'])},
        {'else_if': f'{away} && (max_speed < 55 || (max_speed > 1000'
                    ' && be_region != OTHER && urban_density != RURAL))',
         'multiply_by': str(p['fifty'])},
        {'if': 'road_class == PRIMARY', 'multiply_by': str(p['primary'])},
        {'if': f'{away} && (road_class == RESIDENTIAL'
               ' || road_class == SERVICE || road_class == LIVING_STREET)',
         'multiply_by': str(p['minor'])},
        {'else_if': 'road_class == UNCLASSIFIED',
         'multiply_by': str(p['unclassified'])},
        {'if': f'{away} && urban_density == CITY',
         'multiply_by': str(p['city'])},
        {'else_if': f'{away} && urban_density == RESIDENTIAL',
         'multiply_by': str(p['residential'])},
        {'if': 'true', 'multiply_by': f'sweep * {p["sweep"]} + 0.8'},
        {'if': 'true', 'multiply_by': f'scenic * {p["scenic"]} + 0.7'},
        {'if': 'true', 'multiply_by': f'relief * {p["hills"]} + 0.85'},
        {'if': 'sharp >= 1', 'multiply_by': str(p['sharp'])},
        {'if': 'signals >= 1', 'multiply_by': str(p['signals'])},
    ]
    if rush:
        priority.append({
            'if': 'urban_density != RURAL && (road_class == PRIMARY'
                  ' || road_class == SECONDARY || road_class == TERTIARY)',
            'multiply_by': str(p['rush'])})
    for i, area in enumerate(avoid or []):
        areas.append((f'avoid{i}', area_geometry(area)))
        priority.append({'if': f'in_avoid{i}',
                         'multiply_by': str(area.get('factor', p['avoid']))})
    model = {
        'distance_influence': p['distance_influence'],
        'priority': priority,
        'turn_penalty': [
            {'if': 'prev_jstop == SIGNAL', 'add': str(p['red_light'])},
            {'else_if': 'prev_jstop == BUSY && change_angle > -30'
                        ' && change_angle < 30',
             'add': str(p['busy_cross'])},
            {'else_if': 'prev_jstop == BUSY', 'add': str(p['busy_yield'])},
            {'else_if': 'prev_jstop == YIELD', 'add': str(p['yield'])},
            {'if': 'change_angle <= -120 || change_angle >= 120',
             'add': str(p['hairpin'])},
            {'else_if': 'change_angle <= -60 || change_angle >= 60',
             'add': str(p['turn'])},
        ],
    }
    model['areas'] = {
        'type': 'FeatureCollection',
        'features': [{'type': 'Feature', 'id': name, 'properties': {},
                      'geometry': geometry} for name, geometry in areas],
    }
    return model


def request(points, near, prefs, rush, avoid, offroad='avoid',
            round_trip=None, heading=None, allow=None):
    """near: the points around which town penalties don't apply,
    the hard points as asked (not the soft via points, which only shape
    the route): the same for every request of a plan,
    or moving a via point onto a route would change that route.
    allow: areas where restricted roads may be ridden,
    True for everywhere."""
    body = {
        'points': [[p['lon'], p['lat']] for p in points],
        'profile': 'moto',
        'ch.disable': True,
        'points_encoded': False,
        'elevation': True,
        'instructions': False,
        'calc_points': True,
        'details': DETAILS,
        'custom_model': custom_model(prefs, rush, avoid, offroad, near,
                                     allow),
        # a U-turn at a via point costs heading_penalty
        'pass_through': True,
    }
    if round_trip:
        body['algorithm'] = 'round_trip'
        body['round_trip.distance'] = (round_trip['distance_km'] * 1000
                                       * ROUND_TRIP_SCALE)
        body['round_trip.seed'] = round_trip.get('seed', 0)
    if heading is not None:
        body['headings'] = [heading]
    return body


def restricted(path, prefs, allow=None):
    """The stretches of a route on restricted roads outside the allow
    areas, each with the allow areas that would permit it."""
    route = analyze.Route(path, None)
    classes = route.seg.get('road_class', [])
    speeds = route.seg.get('max_speed', [])
    refs = route.seg.get('street_ref', [])
    names = route.seg.get('street_name', [])
    allowed = [area_geometry(area) for area in allow or []]

    def why(k):
        lon, lat = route.coords[k][:2]
        if any(geo.in_geometry(lon, lat, g) for g in allowed):
            return None
        road_class = str(classes[k]).upper()
        speed = speeds[k]
        if road_class == 'MOTORWAY' and prefs['motorway'] < 1:
            return 'motorway'
        if speed is not None and prefs['max_speed'] < speed < 1000:
            return f'{speed:g} km/h limit'
        if road_class == 'TRUNK' and prefs['trunk'] < 1:
            return 'trunk road'
        return None

    stretches = []
    for k in range(len(route.coords) - 1):
        reason = why(k)
        if not reason:
            continue
        if (
            stretches
            and route.dist[k] - route.dist[stretches[-1]['end']]
            < RESTRICTED_GAP
        ):
            stretch = stretches[-1]
        else:
            stretch = {'start': k, 'why': set(), 'roads': set()}
            stretches.append(stretch)
        stretch['end'] = k + 1
        stretch['why'].add(reason)
        road = refs[k] if k < len(refs) else None
        if not road and k < len(names):
            road = names[k]
        if road:
            stretch['roads'].add(road)
    found = []
    for stretch in stretches:
        start, end = stretch['start'], stretch['end']
        pieces, piece = [], [start]
        for i in range(start + 1, end + 1):
            piece.append(i)
            if route.dist[i] - route.dist[piece[0]] >= ALLOW_PIECE or i == end:
                lons = [route.coords[j][0] for j in piece]
                lats = [route.coords[j][1] for j in piece]
                box = geo.expand((min(lons), min(lats), max(lons), max(lats)),
                                 ALLOW_MARGIN)
                pieces.append({'bbox': [round(v, 5) for v in box]})
                piece = [i]
        found.append({
            'roads': sorted(stretch['roads']),
            'why': sorted(stretch['why']),
            'from_km': route.km(start),
            'to_km': route.km(end),
            'km': round((route.dist[end] - route.dist[start]) / 1000, 1),
            'at': route.latlon(start),
            'allow': pieces,
        })
    return found


def offset(lon, lat, meters, angle):
    return [lon + meters * math.sin(angle)
            / (111320 * math.cos(math.radians(lat))),
            lat + meters * math.cos(angle) / 110540]


def area(points, round_trip):
    """Sample points ([lon, lat]) of the area the route can reach:
    a disk around the start of a round trip,
    or a corridor along the legs between the points."""
    angles = [2 * math.pi * k / 8 for k in range(8)]
    if round_trip:
        start = points[0]
        radius = round_trip['distance_km'] * 1000 / math.pi + 10000
        return [[start['lon'], start['lat']]] + [
            offset(start['lon'], start['lat'], radius * f, a)
            for f in (1 / 3, 2 / 3, 1) for a in angles]
    samples = []
    for a, b in zip(points, points[1:]):
        length = geo.distance(a['lat'], a['lon'], b['lat'], b['lon'])
        margin = min(CORRIDOR_MAX, max(CORRIDOR_MIN, 0.25 * length))
        steps = max(1, math.ceil(length / CORRIDOR_STEP))
        for k in range(steps + 1):
            lon = a['lon'] + (b['lon'] - a['lon']) * k / steps
            lat = a['lat'] + (b['lat'] - a['lat']) * k / steps
            samples.append([lon, lat])
            samples += [offset(lon, lat, margin * f, angle)
                        for f in (0.5, 1) for angle in angles]
    return samples


def around(coords):
    """Sample points ([lon, lat]) within ROUTE_ROOM
    of a planned route's coordinates ([lon, lat, ...])."""
    angles = [2 * math.pi * k / 8 for k in range(8)]
    picked, _ = analyze.resample(coords, ROUTE_STEP)
    samples = []
    for i in picked:
        lon, lat = coords[i][:2]
        samples.append([lon, lat])
        samples += [offset(lon, lat, ROUTE_ROOM, a) for a in angles]
    return samples


def estimate_minutes(points, round_trip):
    if round_trip:
        km = round_trip['distance_km']
    else:
        km = 1.3 * sum(geo.distance(a['lat'], a['lon'], b['lat'], b['lon'])
                       for a, b in zip(points, points[1:])) / 1000
    return math.ceil(km / 50 * 60)
