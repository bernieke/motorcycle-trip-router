"""Summarizing a GraphHopper path for the planner, and writing GPX."""
import bisect
import datetime
import math
from xml.sax.saxutils import escape

import geo
import sun

# Shorter ones are mostly two numbered roads sharing a stretch,
# or offsets at junctions
SIDEQUEST_MIN_KM = 1
SIDEQUEST_MAX_KM = 6
GLARE_ELEVATION = 15
GLARE_ANGLE = 30
TRACE_KM = 10
SIMPLIFY_METERS = 5
# Stop details kept in a GPX waypoint's <cmt>, as key=value;key=value
STOP_KEYS = ('place_id', 'stop_minutes')
# A route retraces itself after a point while the positions
# the same distance before and after it lie within SPUR_GAP meters,
# checked every SPUR_STEP meters
SPUR_STEP = 20
SPUR_GAP = 25
# A via point on such an out-and-back moves this far before its start,
# onto the way in: the start itself is a junction,
# where it could snap to another of its roads
SPUR_BACK = 30


class Route:
    """Per point distance/time and per segment detail values.

    stops: (point index, minutes) pairs,
    the time spent stopped there shifts every later point.
    """

    def __init__(self, path, depart, stops=()):
        self.path = path
        self.depart = depart
        self.coords = path['points']['coordinates']
        n = len(self.coords)
        self.dist = [0.0] * n
        for i in range(1, n):
            a, b = self.coords[i - 1], self.coords[i]
            self.dist[i] = self.dist[i - 1] + geo.distance(a[1], a[0],
                                                           b[1], b[0])
        self.seg = {}
        for name, intervals in path.get('details', {}).items():
            values = [None] * max(n - 1, 0)
            for start, end, value in intervals:
                for k in range(start, end):
                    values[k] = value
            self.seg[name] = values
        self.time = [0.0] * n
        for start, end, ms in path['details'].get('time', []):
            span = self.dist[end] - self.dist[start]
            for k in range(start, end):
                share = ((self.dist[k + 1] - self.dist[k]) / span
                         if span else 1 / (end - start))
                self.time[k + 1] = self.time[k] + ms / 1000 * share
        self.riding_seconds = self.time[-1]
        for index, minutes in stops:
            for k in range(index + 1, n):
                self.time[k] += minutes * 60
        self.edges = [(start, end) for start, end, _ in
                      path['details'].get('edge_id', [])]

    def at(self, i):
        return self.depart + datetime.timedelta(seconds=self.time[i])

    def km(self, i):
        return round(self.dist[i] / 1000, 1)

    def latlon(self, i):
        return [round(self.coords[i][1], 5), round(self.coords[i][0], 5)]

    def heading(self, i, meters=150):
        j = i
        last = len(self.coords) - 1
        while j < last and self.dist[j] - self.dist[i] < meters:
            j += 1
        if j == i:
            return None
        return geo.bearing(self.coords[i][1], self.coords[i][0],
                           self.coords[j][1], self.coords[j][0])

    def turn_angle(self, i):
        """Turn at point i between the segments before and after it."""
        if i <= 0 or i >= len(self.coords) - 1:
            return 0
        a, b, c = self.coords[i - 1], self.coords[i], self.coords[i + 1]
        return geo.angle_diff(geo.bearing(a[1], a[0], b[1], b[0]),
                              geo.bearing(b[1], b[0], c[1], c[0]))

    def km_by(self, name, bucket):
        totals = {}
        for k, value in enumerate(self.seg.get(name, [])):
            key = bucket(value)
            totals[key] = totals.get(key, 0) + self.dist[k + 1] - self.dist[k]
        return {k: round(v / 1000, 1) for k, v in sorted(
            totals.items(), key=lambda kv: -kv[1])}

    def average(self, name):
        values = self.seg.get(name, [])
        total = sum((self.dist[k + 1] - self.dist[k]) * (v or 0)
                    for k, v in enumerate(values))
        return round(total / self.dist[-1], 1) if self.dist[-1] else 0


def speed_limits(route):
    """max_speed per segment,
    with the Belgian legal default where OSM has no limit
    (GraphHopper 11.1 can't estimate those, see BeRegion.java)."""
    limits = []
    regions = route.seg.get('be_region', [])
    urban = route.seg.get('urban_density', [])
    for k, value in enumerate(route.seg.get('max_speed', [])):
        region = str(regions[k]).upper() if k < len(regions) else 'OTHER'
        rural = str(urban[k]).upper() == 'RURAL' if k < len(urban) else True
        if (value is None or value > 1000) and not region == 'OTHER':
            if not rural:
                value = 30 if region == 'BRUSSELS' else 50
            else:
                value = 90 if region == 'WALLONIA' else 70
        limits.append(value)
    return limits


def speed_bucket(value):
    if value is None or value > 1000:
        return 'unknown'
    if value <= 50:
        return '<=50'
    if value <= 70:
        return '51-70'
    if value <= 90:
        return '71-90'
    return '>90'


def junctions(route):
    stops = {'signals': [], 'busy_crossings': [], 'busy_yields': [],
             'yields': 0, 'turns': 0, 'hairpins': 0}
    jstop = route.seg.get('jstop', [])
    for start, end in route.edges[:-1]:
        value = jstop[end - 1] if end - 1 < len(jstop) else None
        angle = route.turn_angle(end)
        where = {'km': route.km(end), 'at': route.latlon(end),
                 'time': route.at(end).strftime('%H:%M')}
        if value == 'SIGNAL':
            stops['signals'].append(where)
        elif value == 'BUSY':
            key = 'busy_crossings' if abs(angle) < 30 else 'busy_yields'
            stops[key].append(where)
        elif value == 'YIELD':
            stops['yields'] += 1
        if abs(angle) >= 120:
            stops['hairpins'] += 1
        elif abs(angle) >= 60:
            stops['turns'] += 1
    signals = route.seg.get('signals', [])
    sharp = route.seg.get('sharp', [])
    stops['signals_mid_road'] = sum(signals[s] or 0 for s, _ in route.edges)
    stops['sharp_bends'] = sum(sharp[s] or 0 for s, _ in route.edges)
    return stops


def sidequests(route, waypoints=()):
    """Places where the route leaves a road and rejoins it shortly after:
    a detour, or a shortcut that costs two turns out of and into traffic.

    Only numbered roads count: street names change too often
    within villages to tell a side quest from the same street.
    Roundabouts count as part of the road they are on,
    and going off a road to reach one of the route's own points
    (waypoint indices) is intended.
    """
    refs = route.seg.get('street_ref', [])
    names = route.seg.get('street_name', [])
    roundabout = route.seg.get('roundabout', [])
    runs = []
    for k in range(len(route.coords) - 1):
        if k < len(roundabout) and roundabout[k] and runs:
            runs[-1][2] = k + 1
            continue
        key = (refs[k] if k < len(refs) else None) or ''
        if runs and runs[-1][0] == key:
            runs[-1][2] = k + 1
        else:
            runs.append([key, k, k + 1])
    found = []
    for i, (key, _, leave) in enumerate(runs):
        if not key:
            continue
        for j in range(i + 2, len(runs)):
            rejoin = runs[j][1]
            gap = route.dist[rejoin] - route.dist[leave]
            if gap > SIDEQUEST_MAX_KM * 1000:
                break
            if runs[j][0] == key:
                # a stretch without number but with the road's own name
                # is the same road missing its number tag
                own = {names[k] for k in (leave - 1, rejoin)
                       if 0 <= k < len(names)}
                via = sorted({r[0] for r in runs[i + 1:j] if r[0]} | {
                    names[k] for k in range(leave, rejoin)
                    if k < len(names) and names[k]} - own)
                if (
                    gap >= SIDEQUEST_MIN_KM * 1000 and via
                    and not any(leave <= w <= rejoin for w in waypoints)
                ):
                    a, b = route.coords[leave], route.coords[rejoin]
                    found.append({
                        'road': key,
                        'via': via,
                        'leave_km': route.km(leave),
                        'rejoin_km': route.km(rejoin),
                        'off_road_km': round(gap / 1000, 1),
                        'beeline_km': round(geo.distance(
                            a[1], a[0], b[1], b[0]) / 1000, 1),
                        'at': route.latlon(leave),
                    })
                break
    return found


def sunlight(route):
    first = route.coords[0]
    rise, sets = sun.rise_set(route.depart.date(), first[1], first[0],
                              route.depart.tzinfo)
    dark, glare = [], []

    def add(ranges, n, i, extra):
        """Extends the last range when sample n follows it."""
        if ranges and ranges[-1]['to_n'] == n - 1:
            ranges[-1].update(to_n=n, to_km=route.km(i),
                              to_time=route.at(i).strftime('%H:%M'))
        else:
            ranges.append({'to_n': n, 'from_km': route.km(i),
                           'to_km': route.km(i),
                           'from_time': route.at(i).strftime('%H:%M'),
                           'to_time': route.at(i).strftime('%H:%M'),
                           **extra})

    samples = []
    next_km = 0
    for i in range(len(route.coords)):
        if route.dist[i] >= next_km:
            samples.append(i)
            next_km += 1000
    for n, i in enumerate(samples):
        lon, lat = route.coords[i][0], route.coords[i][1]
        elevation, azimuth = sun.position(route.at(i), lat, lon)
        heading = route.heading(i)
        if elevation < sun.HORIZON:
            add(dark, n, i, {})
        elif (
            heading is not None and elevation <= GLARE_ELEVATION
            and abs(geo.angle_diff(heading, azimuth)) <= GLARE_ANGLE
        ):
            add(glare, n, i, {'sun_elevation': round(elevation)})
    for ranges in (dark, glare):
        for r in ranges:
            del r['to_n']
    return {
        'sunrise': rise.strftime('%H:%M') if rise else None,
        'sunset': sets.strftime('%H:%M') if sets else None,
        'dark': dark,
        'sun_in_eyes': glare,
    }


def trace(route):
    road = route.seg.get('street_ref', [])
    name = route.seg.get('street_name', [])
    points = []
    next_km = 0
    for i in range(len(route.coords)):
        if route.dist[i] >= next_km or i == len(route.coords) - 1:
            k = min(i, len(road) - 1)
            points.append({
                'km': route.km(i), 'at': route.latlon(i),
                'time': route.at(i).strftime('%H:%M'),
                'road': ' '.join(filter(None, (
                    road[k] if road else None, name[k] if name else None))),
            })
            next_km += TRACE_KM * 1000
    return points


def waypoint_indices(path, coords):
    """Route point index of every snapped request point, in order."""
    snapped = path.get('snapped_waypoints', {}).get('coordinates', [])
    indices = []
    start = 0
    for lon, lat, *_ in snapped:
        best = min(range(start, len(coords)), key=lambda i: geo.distance(
            lat, lon, coords[i][1], coords[i][0]))
        indices.append(best)
        start = best
    return indices


def cumulative(coords):
    cum = [0.0]
    for a, b in zip(coords, coords[1:]):
        cum.append(cum[-1] + geo.distance(a[1], a[0], b[1], b[0]))
    return cum


def via_indices(path, points):
    """(request point index, route point index) of the soft via points,
    which only shape the route: not the start or the end,
    and not a stop (with a place or a stop time)."""
    coords = path['points']['coordinates']
    for n, k in enumerate(waypoint_indices(path, coords)):
        p = points[n]
        if p.get('soft') and not (
            n in (0, len(points) - 1)
            or p.get('place_id') or p.get('stop_minutes')
        ):
            yield n, k


def closest_on(path, lat, lon, start, end):
    """The point of the route between route points start and end
    closest to (lat, lon): ([lon, lat], meters away).
    It stays off the ends of the route segment it is on:
    they can be junctions, where it could snap to another road."""
    coords = path['points']['coordinates']
    kx = 111320 * math.cos(math.radians(lat))
    best = None
    for i in range(start, max(start + 1, end)):
        a, b = coords[i], coords[i + 1]
        ax, ay = (a[0] - lon) * kx, (a[1] - lat) * 110540
        dx, dy = (b[0] - a[0]) * kx, (b[1] - a[1]) * 110540
        length = dx * dx + dy * dy
        t = 0.5 if not length else max(
            0.1, min(0.9, -(ax * dx + ay * dy) / length))
        d = math.hypot(ax + t * dx, ay + t * dy)
        if best is None or d < best[1]:
            best = ([a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])], d)
    return best


def spurs(path, points):
    """Via points the route only reaches by riding in
    and back out the same way: {request point index: base},
    base being a point ([lon, lat]) on the way in,
    SPUR_BACK before the out-and-back starts,
    in the middle of a route segment: never a junction."""
    coords = path['points']['coordinates']
    cum = cumulative(coords)
    out = {}
    for n, k in via_indices(path, points):
        meters = 0
        while True:
            d = meters + SPUR_STEP
            i = bisect.bisect_right(cum, cum[k] - d) - 1
            j = bisect.bisect_left(cum, cum[k] + d)
            if i < 0 or j >= len(coords) or geo.distance(
                coords[i][1], coords[i][0], coords[j][1], coords[j][0]
            ) > SPUR_GAP:
                break
            meters = d
        if meters:
            i = max(0, bisect.bisect_right(
                cum, cum[k] - meters - SPUR_BACK) - 1)
            a, b = coords[i], coords[i + 1]
            out[n] = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]
    return out


def summarize(path, depart, points=()):
    """points: the request points;
    `stop_minutes` on a via point adds the time spent there
    (lunch, coffee) to everything after it."""
    indices = waypoint_indices(path, path['points']['coordinates'])
    stops = [(index, p['stop_minutes'])
             for index, p in zip(indices, points) if p.get('stop_minutes')]
    route = Route(path, depart, stops)
    route.seg['speed_limit'] = speed_limits(route)
    hours, rest = divmod(int(route.riding_seconds), 3600)
    arrivals = [
        {'name': p.get('name') or p.get('query'), 'km': route.km(index),
         'arrive': route.at(index).strftime('%H:%M'),
         **({'leave': (route.at(index) + datetime.timedelta(
             minutes=p['stop_minutes'])).strftime('%H:%M')}
            if p.get('stop_minutes') else {})}
        for index, p in zip(indices, points)]
    return route, {
        'distance_km': route.km(len(route.coords) - 1),
        'riding_time': f'{hours}h{rest // 60:02d}',
        'points': arrivals,
        'start': depart.strftime('%Y-%m-%d %H:%M'),
        'finish': route.at(len(route.coords) - 1).strftime('%H:%M'),
        'ascent_m': round(path.get('ascend', 0)),
        'descent_m': round(path.get('descend', 0)),
        'km_by_speed_limit': route.km_by('speed_limit', speed_bucket),
        'km_by_road_class': route.km_by('road_class', lambda v: v),
        'km_by_urban_density': route.km_by('urban_density', lambda v: v),
        'smooth_curves_0_15': route.average('sweep'),
        'scenic_0_15': route.average('scenic'),
        'junctions': junctions(route),
        'sidequests': sidequests(route, indices[1:-1]),
        'sun': sunlight(route),
        'trace': trace(route),
    }


def gpx(route, name, waypoints=()):
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="router" '
        'xmlns="http://www.topografix.com/GPX/1/1">',
        f'  <metadata><name>{escape(name)}</name></metadata>',
    ]
    for w in waypoints:
        if w.get('name'):
            cmt = ';'.join(f'{k}={w[k]}' for k in STOP_KEYS if w.get(k))
            cmt = f'<cmt>{escape(cmt)}</cmt>' if cmt else ''
            desc = (f'<desc>{escape(w["note"])}</desc>'
                    if w.get('note') else '')
            lines.append(f'  <wpt lat="{w["lat"]:.6f}" lon="{w["lon"]:.6f}">'
                         f'<name>{escape(w["name"])}</name>{cmt}{desc}'
                         '</wpt>')
    lines.append(f'  <trk><name>{escape(name)}</name><trkseg>')
    for c in route.coords:
        ele = f'<ele>{c[2]:.0f}</ele>' if len(c) > 2 else ''
        lines.append(f'    <trkpt lat="{c[1]:.6f}" lon="{c[0]:.6f}">{ele}'
                     '</trkpt>')
    lines.append('  </trkseg></trk>')
    lines.append('</gpx>')
    return '\n'.join(lines) + '\n'


def simplify(points, tolerance=SIMPLIFY_METERS):
    """Douglas-Peucker on [lon, lat, ...] points, tolerance in meters."""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        worst, index = 0, None
        for i in range(first + 1, last):
            d = geo.segment_distance(points[i][1], points[i][0],
                                     points[first], points[last])
            if d > worst:
                worst, index = d, i
        if index is not None and worst > tolerance:
            keep[index] = True
            stack += [(first, index), (index, last)]
    return [p for p, k in zip(points, keep) if k]


def encode_polyline(points):
    """Google encoded polyline (precision 5) of [lon, lat, ...] points."""
    out = []
    last = (0, 0)
    for p in points:
        current = (round(p[1] * 1e5), round(p[0] * 1e5))
        for value in (current[0] - last[0], current[1] - last[1]):
            value = ~(value << 1) if value < 0 else value << 1
            while value >= 0x20:
                out.append(chr((0x20 | (value & 0x1f)) + 63))
                value >>= 5
            out.append(chr(value + 63))
        last = current
    return ''.join(out)


def decode_polyline(text):
    """[lon, lat] points of a Google encoded polyline (precision 5)."""
    points, index, lat, lon = [], 0, 0, 0
    while index < len(text):
        deltas = []
        for _ in range(2):
            result, shift = 0, 0
            while True:
                byte = ord(text[index]) - 63
                index += 1
                result |= (byte & 0x1f) << shift
                shift += 5
                if byte < 0x20:
                    break
            deltas.append(~(result >> 1) if result & 1 else result >> 1)
        lat += deltas[0]
        lon += deltas[1]
        points.append([lon / 1e5, lat / 1e5])
    return points


def resample(points, step):
    """Indices of points about `step` meters apart, always including the last,
    plus the cumulative distance of every point."""
    dist = [0.0]
    for a, b in zip(points, points[1:]):
        dist.append(dist[-1] + geo.distance(a[1], a[0], b[1], b[0]))
    picked = [0]
    for i in range(1, len(points)):
        if dist[i] - dist[picked[-1]] >= step:
            picked.append(i)
    if picked[-1] != len(points) - 1:
        picked.append(len(points) - 1)
    return picked, dist
