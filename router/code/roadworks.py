"""Planned and current road works / closures along a route."""
import datetime
import os

import requests
from rasterio.warp import transform

import analyze
import geo

GIPOD = ('https://geo.api.vlaanderen.be/GIPOD/ogc/features/collections/'
         'HINDERGEVOLG/items')
FLANDERS = (2.5, 50.67, 5.95, 51.51)
# Undocumented endpoints behind the public Trafiroutes map:
# points only, in Belgian Lambert 72, without dates
TRAFIROUTES = 'https://trafiroutes.wallonie.be/trafiroutes/Rest/api/viewer/event/'
WALLONIA = (2.84, 49.49, 6.41, 50.82)
TRAFIROUTES_NEAR = 150
TOMTOM = 'https://api.tomtom.com/maps/orbis/traffic/incidents/details'
TOMTOM_KEY = os.environ.get('TOMTOM_API_KEY')
TOMTOM_FIELDS = 'incidents(type,geometry(type,coordinates),properties.*)'
TOMTOM_CATEGORIES = 'roadWorks,roadClosed,laneClosed,jam,flooding'
CHUNK = 15000
SPACING = 50
NEAR = 25


def overlaps(box, other):
    return not (box[2] < other[0] or other[2] < box[0]
                or box[3] < other[1] or other[3] < box[1])


def sections(points):
    """Route split into parts of about CHUNK meters:
    (points every SPACING meters, their distances, bbox)."""
    picked, dist = analyze.resample(points, SPACING)
    parts = []
    start = 0
    for k in range(1, len(picked)):
        if dist[picked[k]] - dist[picked[start]] >= CHUNK or (
                k == len(picked) - 1):
            sample = [points[i] for i in picked[start:k + 1]]
            box = geo.expand((min(p[0] for p in sample),
                              min(p[1] for p in sample),
                              max(p[0] for p in sample),
                              max(p[1] for p in sample)), 100)
            parts.append((sample, [dist[i] for i in picked[start:k + 1]],
                          box))
            start = k
    return parts


def hit(sample, dists, geometry):
    """km of the first route sample near the geometry, or None."""
    box = geo.expand(geo.bbox(geometry), NEAR)
    for p, d in zip(sample, dists):
        if (
            box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]
            and geo.near_geometry(p[1], p[0], geometry, NEAR)
        ):
            return round(d / 1000, 1)
    return None


def parse(value):
    return datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))


def gipod(parts, start, end):
    found = {}
    for sample, dists, box in parts:
        if not overlaps(box, FLANDERS):
            continue
        url = GIPOD
        params = {'f': 'json', 'limit': 1000,
                  'bbox': ','.join(f'{v:.5f}' for v in box)}
        while url:
            response = requests.get(url, params=params, timeout=60)
            response.raise_for_status()
            data = response.json()
            for feature in data.get('features', []):
                props = feature['properties']
                if props.get('ConsequenceTreeLevel0') != (
                        'Gemotoriseerd verkeer'):
                    continue
                if (
                    parse(props['HindranceStart']) > end
                    or parse(props['HindranceEnd']) < start
                ):
                    continue
                key = (props['HindranceGipodId'], props['Consequence'])
                if key in found or not feature.get('geometry'):
                    continue
                km = hit(sample, dists, feature['geometry'])
                if km is not None:
                    found[key] = {
                        'source': 'GIPOD',
                        'km': km,
                        'what': props['Consequence'],
                        'severe': props.get('SevereHindrance'),
                        'description': props.get('HindranceDescription'),
                        'by': props.get('HindranceOwner'),
                        'from': props['HindranceStart'][:10],
                        'until': props['HindranceEnd'][:10],
                    }
            url = next((link['href'] for link in data.get('links', [])
                        if link.get('rel') == 'next'), None)
            params = None
    return list(found.values())


def trafiroutes(parts, start, end):
    if not any(overlaps(box, WALLONIA) for _, _, box in parts):
        return []
    now = datetime.datetime.now().astimezone()
    feeds = {'planned': f'prev/FR/{max(1, (end - now).days + 1)}'}
    if start - now < datetime.timedelta(days=1):
        feeds['now: works'] = 'EVENEMENT_REEL_CHANTIER/FR/'
        feeds['now: incident'] = 'EVENEMENT_REEL_INCIDENT/FR/'
    found = {}
    for when, feed in feeds.items():
        response = requests.get(TRAFIROUTES + feed, timeout=60)
        response.raise_for_status()
        events = response.json()
        if not events:
            continue
        lons, lats = transform('EPSG:31370', 'EPSG:4326',
                               [e['x'] for e in events],
                               [e['y'] for e in events])
        for event, lon, lat in zip(events, lons, lats):
            geometry = {'type': 'Point', 'coordinates': [lon, lat]}
            for sample, dists, box in parts:
                if not (box[0] - 0.01 <= lon <= box[2] + 0.01
                        and box[1] - 0.01 <= lat <= box[3] + 0.01):
                    continue
                km = next((round(d / 1000, 1)
                           for p, d in zip(sample, dists)
                           if geo.near_geometry(p[1], p[0], geometry,
                                                TRAFIROUTES_NEAR)), None)
                if km is not None and event['idEvenement'] not in found:
                    found[event['idEvenement']] = {
                        'source': 'Trafiroutes',
                        'km': km,
                        'what': event.get('libelleTypeEvtTrf'),
                        'description': event.get('evtTitle'),
                        'when': when,
                    }
    return list(found.values())


def tomtom(parts, start, end):
    if not TOMTOM_KEY:
        return None
    found = {}
    for sample, dists, box in parts:
        response = requests.get(TOMTOM, timeout=60, params={
            'apiVersion': 2,
            'bbox': ','.join(f'{v:.5f}' for v in box),
            'timeValidity': 'present,future',
            'iconCategories': TOMTOM_CATEGORIES,
        }, headers={'TomTom-Api-Key': TOMTOM_KEY,
                    'Attributes': TOMTOM_FIELDS})
        response.raise_for_status()
        for incident in response.json().get('incidents', []):
            props = incident.get('properties', {})
            if props.get('startTime') and parse(props['startTime']) > end:
                continue
            if props.get('endTime') and parse(props['endTime']) < start:
                continue
            km = hit(sample, dists, incident['geometry'])
            ident = (props.get('from'), props.get('to'),
                     props.get('iconCategory'))
            if km is None or ident in found:
                continue
            found[ident] = {
                'source': 'TomTom',
                'km': km,
                'what': props.get('iconCategory'),
                'description': '; '.join(
                    e.get('description', '')
                    for e in props.get('events', [])),
                'road': ', '.join(props.get('roadNumbers') or []),
                'between': f'{props.get("from")} - {props.get("to")}',
                'from': props.get('startTime'),
                'until': props.get('endTime'),
            }
    return list(found.values())


SOURCES = (('GIPOD (Flanders)', gipod),
           ('Trafiroutes (Wallonia, no dates)', trafiroutes),
           ('TomTom', tomtom))


def sources():
    return [name for name, _ in SOURCES
            if TOMTOM_KEY or not name == 'TomTom']


def check(points, start, end):
    parts = sections(points)
    result = {'items': [], 'sources': {}}
    for name, source in SOURCES:
        try:
            items = source(parts, start, end)
        except requests.RequestException as e:
            result['sources'][name] = f'failed: {e}'
            continue
        if items is None:
            result['sources'][name] = 'not configured'
            continue
        result['sources'][name] = 'ok'
        result['items'].extend(items)
    result['items'].sort(key=lambda item: item['km'])
    return result
