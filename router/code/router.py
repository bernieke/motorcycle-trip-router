#!/usr/bin/env python3
"""HTTP API for the motorcycle route planner (used by the router MCP)."""
import collections
import datetime
import json
import logging
import threading
import time
import uuid

import requests
from flask import Flask, jsonify, render_template, request

import analyze
import geo
import places
import plan
import roadworks
import traffic
from engine import Busy, Engine

NOMINATIM = 'https://nominatim.openstreetmap.org/search'
USER_AGENT = 'router/1.0 (personal motorcycle route planner)'
CHECK_SPEED = 55
# Planned routes kept for follow-up requests (places along them),
# lost on restart
KEEP_ROUTES = 100
LOOP_ATTEMPTS = 5
# Soft via points only shape the route: each moves onto the route
# planned without it when that passes within its radius_km
# (SOFT_RADIUS_KM by default); further away it stays,
# an out-and-back to it cut short. Then the route is planned again.
SOFT_PASSES = 3
SOFT_RADIUS_KM = 2
# A route allowed on trunk roads and roads above max_speed is offered
# when it saves at least this many minutes and this share of the riding
# time
SHORTCUT_MINUTES = 10
SHORTCUT_SHARE = 0.1
NO_GOOGLE = 'skipped: no GOOGLE_API_KEY configured'

logging.basicConfig(level=logging.INFO,
                    format='%(asctime)s %(name)s %(levelname)s %(message)s')
log = logging.getLogger('router')
app = Flask(__name__)
engine = Engine('/data')
nominatim_lock = threading.Lock()
routes = collections.OrderedDict()
routes_lock = threading.Lock()


def nominatim(query, limit):
    with nominatim_lock:
        response = requests.get(NOMINATIM, timeout=30, params={
            'q': query, 'format': 'jsonv2', 'limit': limit,
        }, headers={'User-Agent': USER_AGENT})
        time.sleep(1)
    response.raise_for_status()
    return [{'name': r['display_name'], 'lat': float(r['lat']),
             'lon': float(r['lon']), 'type': r.get('type')}
            for r in response.json()]


def resolve(points):
    resolved = []
    for p in points:
        extra = {k: p[k] for k in ('name', 'note', 'place_id', 'stop_minutes',
                                   'soft', 'radius_km')
                 if k in p}
        if 'lat' in p and 'lon' in p:
            resolved.append({'lat': float(p['lat']), 'lon': float(p['lon']),
                             **extra})
            continue
        found = nominatim(p['query'], 1)
        if not found:
            raise ValueError(f'location not found: {p["query"]}')
        resolved.append({'lat': found[0]['lat'], 'lon': found[0]['lon'],
                         'query': p['query'], **extra,
                         'found': found[0]['name']})
    return resolved


def label(p):
    return (p.get('name') or p.get('query')
            or f'{p["lat"]:.5f}, {p["lon"]:.5f}')


def keep(route):
    route_id = uuid.uuid4().hex[:8]
    with routes_lock:
        routes[route_id] = route
        while len(routes) > KEEP_ROUTES:
            routes.popitem(last=False)
    return route_id


def traffic_check(points, times):
    if not traffic.KEY:
        return NO_GOOGLE
    try:
        return traffic.check(points, times)
    except (RuntimeError, requests.RequestException) as e:
        return {'error': str(e)}


@app.errorhandler(Busy)
def busy(e):
    return jsonify(status='building', message=str(e),
                   retry='call again in a few minutes'), 202


@app.errorhandler(ValueError)
def bad_request(e):
    return jsonify(status='error', message=str(e)), 400


@app.errorhandler(RuntimeError)
def failed(e):
    return jsonify(status='error', message=str(e)), 500


@app.get('/status')
def status():
    return jsonify(**engine.status(), features={
        'places': bool(places.KEY),
        'traffic': bool(traffic.KEY),
        'roadworks': roadworks.sources(),
    }, limits={k: plan.PREFS[k]
               for k in ('motorway', 'max_speed', 'prefer_max_speed')})


@app.get('/')
def index():
    """Page to list and delete graphs."""
    return render_template('index.html')


@app.post('/build')
def build():
    """Builds a graph for a list of Geofabrik region ids in advance:
    {"name": "Belgium", "regions": ["belgium", ...]}."""
    body = request.get_json()
    name = engine.prebuild(body['name'], body['regions'])
    return jsonify(status='building', graph=name), 202


@app.get('/extracts')
def extracts():
    return jsonify(engine.regions.downloaded())


@app.get('/graphs/<name>/shapes')
def graph_shapes(name):
    meta = engine.meta(name)
    if not meta:
        raise ValueError(f'no graph {name}')
    return jsonify(engine.regions.shapes(meta['regions']))


@app.delete('/graphs/<name>')
def delete_graph(name):
    engine.delete(name)
    return jsonify(status='ok')


@app.get('/geocode')
def geocode():
    return jsonify(nominatim(request.args['q'],
                             int(request.args.get('limit', 5))))


@app.post('/plan')
def plan_route():
    body = request.get_json()
    log.info('plan %s', json.dumps(body, ensure_ascii=False))
    points = resolve(body['points'])
    marks = resolve(body.get('marks') or [])
    round_trip = body.get('round_trip')
    if round_trip and len(points) > 1:
        raise ValueError('a round trip takes a single start point')
    if not round_trip and len(points) < 2:
        raise ValueError('give a destination, via points or round_trip')
    depart = plan.local_time(body.get('depart'), points[0]['lat'],
                             points[0]['lon'])
    prefs = {**plan.PREFS, **body.get('prefs', {})}
    unknown = set(prefs) - set(plan.PREFS)
    if unknown:
        raise ValueError(f'unknown prefs: {", ".join(sorted(unknown))}')
    offroad = body.get('offroad', 'avoid')
    if offroad not in plan.OFFROAD:
        raise ValueError(f'offroad is one of {", ".join(plan.OFFROAD)}')
    trip = body.get('trip') or body.get('name')
    lonlats = [[p['lon'], p['lat']] for p in points]
    regions = engine.regions.covering(plan.area(points, round_trip),
                                      lonlats)
    if not regions:
        raise ValueError('no OpenStreetMap extract covers this area')
    key = engine.use(regions, trip)
    rush = body.get('rush')
    auto_rush = rush is None
    if auto_rush:
        rush = plan.in_rush(depart,
                            plan.estimate_minutes(points, round_trip))
    avoid = body.get('avoid')
    allow = body.get('allow')
    heading = round_trip.get('heading') if round_trip else None
    # the start and the end are where the rider is going
    points[0].pop('soft', None)
    points[-1].pop('soft', None)
    asked = [dict(p) for p in points if not p.get('soft')]

    def route(rush, via=None, lift=None):
        """lift: 'roads' rides trunk roads and roads above max_speed
        everywhere, 'all' every restricted road, motorways too."""
        used = {**prefs, 'max_speed': 1000, 'trunk': 1} if lift else prefs
        # A round trip's random points can land on roads this request
        # blocks (forest tracks): another seed picks other points.
        for attempt in range(LOOP_ATTEMPTS if round_trip else 1):
            try:
                result = engine.route(key, plan.request(
                    via or points, asked, used, rush, avoid, offroad,
                    round_trip, heading, True if lift == 'all' else allow))
                return result['paths'][0]
            except ValueError as e:
                if not (
                    round_trip and 'not found' in str(e)
                    and attempt < LOOP_ATTEMPTS - 1
                ):
                    raise
                round_trip['seed'] = round_trip.get('seed', 0) + 1

    try:
        path = route(rush)
    except ValueError as e:
        if round_trip or 'not found' not in str(e):
            raise
        stretches = plan.restricted(route(rush, lift='all'), prefs, allow)
        if not stretches:
            raise
        return jsonify(
            status='restricted',
            message='There is only a route over restricted roads. Ask the '
                    'rider whether to allow these stretches, then plan again '
                    'with their allow areas added to allow.',
            stretches=stretches)
    if auto_rush and not rush and plan.in_rush(depart,
                                               path['time'] / 60000):
        rush = True
        path = route(rush)
    while True:
        near = engine.regions.covering(
            plan.around(path['points']['coordinates']), lonlats)
        if set(near) <= set(engine.meta(key)['regions']):
            break
        regions = sorted(set(regions) | set(near))
        key = engine.use(regions, trip)
        path = route(rush)
    origins = {id(p): (p['lat'], p['lon']) for p in points}
    for _ in range(SOFT_PASSES):
        spurs = analyze.spurs(path, points)
        moves = {}
        for n, _ in analyze.via_indices(path, points):
            # the route without this one point, from its previous
            # to its next point
            bypass = route(rush, points[:n] + points[n + 1:])
            indices = analyze.waypoint_indices(
                bypass, bypass['points']['coordinates'])
            p = points[n]
            new, away = analyze.closest_on(
                bypass, *origins[id(p)], indices[n - 1], indices[n])
            if away > p.get('radius_km', SOFT_RADIUS_KM) * 1000:
                new = spurs.get(n)
            if new and geo.distance(p['lat'], p['lon'],
                                    new[1], new[0]) > 1:
                moves[n] = new
        if not moves:
            break
        for n, new in moves.items():
            points[n]['lon'], points[n]['lat'] = new[0], new[1]
        path = route(rush)
    result, summary = analyze.summarize(path, depart, points)
    moved = [{'name': label(p), 'moved_m': round(geo.distance(
                  *origins[id(p)], p['lat'], p['lon']))}
             for p in points if not origins[id(p)] == (p['lat'], p['lon'])]
    if moved:
        summary['moved_via_points'] = moved
    summary['rush_hour_rules'] = rush
    summary['offroad'] = offroad
    if round_trip:
        summary['round_trip_seed'] = round_trip.get('seed', 0)
    summary['regions'] = key
    # Motorways are only offered when there is no route without them
    if not round_trip:
        free = route(rush, lift='roads')
        saves = (path['time'] - free['time']) / 60000
        stretches = plan.restricted(free, prefs, allow)
        if stretches and saves >= max(
            SHORTCUT_MINUTES, SHORTCUT_SHARE * path['time'] / 60000
        ):
            summary['restricted_shortcut'] = {
                'saves_minutes': round(saves),
                'saves_km': round(
                    (path['distance'] - free['distance']) / 1000, 1),
                'stretches': stretches,
            }
    if body.get('traffic'):
        summary['traffic'] = traffic_check(
            [c[:2] for c in result.coords],
            [result.at(i) for i in range(len(result.coords))])
    name = body.get('name') or f'route {depart:%Y-%m-%d %H:%M}'
    # via points without a name only shape the route;
    # a waypoint stays where its point was asked, wherever the route passes
    waypoints = [
        {**p, 'name': label(p), 'lat': origins[id(p)][0],
         'lon': origins[id(p)][1]} for n, p in enumerate(points)
        if p.get('name') or p.get('place_id') or p.get('stop_minutes')
        or n in (0, len(points) - 1)]
    # marks go before the end point, which has to stay the last waypoint
    placed = []
    for m in marks:
        near = [geo.distance(m['lat'], m['lon'], c[1], c[0])
                for c in result.coords]
        i = min(range(len(near)), key=near.__getitem__)
        placed.append((i, near[i], {**m, 'name': label(m)}))
    placed.sort(key=lambda x: x[0])
    if placed:
        summary['marks'] = [
            {'name': m['name'], 'km': result.km(i),
             'off_route_km': round(meters / 1000, 1)}
            for i, meters, m in placed]
    cut = len(waypoints) - 1 if len(waypoints) > 1 else len(waypoints)
    waypoints[cut:cut] = [m for _, _, m in placed]
    return jsonify(
        status='ok', route_id=keep(result), summary=summary,
        gpx=analyze.gpx(result, name, waypoints),
        polyline=analyze.encode_polyline(analyze.simplify(result.coords)),
        waypoints=waypoints)


@app.post('/places')
def find_places():
    body = request.get_json()
    if not places.KEY:
        raise ValueError('finding places needs the Google Places API, and '
                         'this router has no GOOGLE_API_KEY')
    if body.get('route_id'):
        with routes_lock:
            route = routes.get(body['route_id'])
        if route is None:
            raise ValueError('unknown route_id (planned too long ago or the'
                             ' service restarted): plan the route again')
    else:
        if not body.get('depart') or body['depart'] == 'now':
            raise ValueError('a route that was not planned here needs '
                             'depart, the local time at its start')
        route, _ = track_route(body)
    return jsonify(status='ok', **places.find(
        route, float(body['from_km']), float(body['to_km']), body['query'],
        body.get('included_type'), body.get('stop_minutes', 0)))


def track_route(body):
    """A route from a track (polyline, waypoints), ridden at average_kmh
    from depart: the route and its stops, (point index, waypoint) pairs,
    the waypoints with a place or a stop time."""
    points = analyze.decode_polyline(body['polyline'])
    if len(points) < 2:
        raise ValueError('the route has no track or route points')
    depart = plan.local_time(body.get('depart'), points[0][1], points[0][0])
    speed = float(body.get('average_kmh') or CHECK_SPEED)
    _, dist = analyze.resample(points, 1000)
    ms = dist[-1] / (speed / 3.6) * 1000
    stops = [(min(range(len(points)), key=lambda i: geo.distance(
        w['lat'], w['lon'], points[i][1], points[i][0])), w)
        for w in body.get('waypoints') or []
        if w.get('place_id') or w.get('stop_minutes')]
    route = analyze.Route({
        'points': {'coordinates': points},
        'details': {'time': [[0, len(points) - 1, ms]]},
    }, depart, [(i, w.get('stop_minutes') or 0) for i, w in stops])
    return route, stops


@app.post('/check')
def check_route():
    body = request.get_json()
    live = body.get('depart', 'now') == 'now'
    route, stops = track_route(body)
    points, depart = route.coords, route.depart
    speed = float(body.get('average_kmh') or CHECK_SPEED)
    times = [route.at(i) for i in range(len(points))]
    end = times[-1]
    result = {
        'distance_km': route.km(len(points) - 1),
        'start': depart.strftime('%Y-%m-%d %H:%M'),
        'finish_estimate': end.strftime('%H:%M'),
        'assumed_average_kmh': speed,
        'stops': [place_check(w, route.at(i)) for i, w in stops],
        'traffic': traffic_check(points, None if live else times),
        'roadworks': roadworks.check(
            points, depart, max(end, depart + datetime.timedelta(hours=1))),
        'sun': analyze.sunlight(route),
    }
    return jsonify(status='ok', **result)


def place_check(waypoint, arrive):
    if not places.KEY:
        return {'waypoint': waypoint.get('name'), 'opening_hours': NO_GOOGLE}
    try:
        return places.stop(waypoint, arrive)
    except (RuntimeError, requests.RequestException) as e:
        return {'waypoint': waypoint.get('name'), 'error': str(e)}


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8000, threaded=True)
