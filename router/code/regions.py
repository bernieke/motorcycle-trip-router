"""Geofabrik extracts: picking the ones covering an area,
and keeping downloaded and preprocessed copies of them."""
import json
import math
import os
import threading
import time

import requests
from rasterio import features, transform

import geo
import prepare
import rasters

INDEX_URL = 'https://download.geofabrik.de/index-v1.json'
INDEX_MAX_AGE = 7 * 86400
LAND_URL = ('https://raw.githubusercontent.com/nvkelso/natural-earth-vector/'
            'v5.1.2/geojson/ne_10m_land.geojson')
# degrees (about 500 m); route points match land within 2 cells,
# as the coastline is simplified
LAND_CELL = 0.005
LAND_NEAR = 2


class Regions:
    def __init__(self, data):
        self.data = data
        self.dir = os.path.join(data, 'extracts')
        os.makedirs(self.dir, exist_ok=True)
        self.index = None
        self.landmasses = None

    def load_index(self):
        path = os.path.join(self.data, 'index-v1.json')
        if (
            not os.path.exists(path)
            or time.time() - os.path.getmtime(path) > INDEX_MAX_AGE
        ):
            response = requests.get(INDEX_URL, timeout=120)
            response.raise_for_status()
            part = f'{path}.{threading.get_ident()}.part'
            with open(part, 'wb') as f:
                f.write(response.content)
            os.rename(part, path)
            self.index = None
        if self.index is None:
            with open(path) as f:
                features = json.load(f)['features']
            parents = {f['properties'].get('parent') for f in features}
            self.index = {}
            for f in features:
                if not f.get('geometry'):
                    continue
                box = geo.bbox(f['geometry'])
                self.index[f['properties']['id']] = {
                    'name': f['properties']['name'],
                    'url': f['properties']['urls']['pbf'],
                    'geometry': f['geometry'],
                    'bbox': box,
                    'area': (box[2] - box[0]) * (box[3] - box[1]),
                    'parent': f['properties'].get('parent'),
                    'split': f['properties']['id'] in parents,
                }
        return self.index

    def path(self, region):
        """Names from the continent down to the region."""
        index = self.load_index()
        names = []
        while region in index:
            names.insert(0, index[region]['name'])
            region = index[region]['parent']
        return names

    def shapes(self, regions):
        """GeoJSON outlines of the regions."""
        index = self.load_index()
        return {
            'type': 'FeatureCollection',
            'features': [{
                'type': 'Feature',
                'properties': {'id': r, 'name': index[r]['name']},
                'geometry': index[r]['geometry'],
            } for r in regions if r in index],
        }

    def land(self):
        """Natural Earth land polygons (continents and islands),
        with their bounding boxes."""
        if self.landmasses is None:
            path = os.path.join(self.data, 'ne_10m_land.geojson')
            if not os.path.exists(path):
                response = requests.get(LAND_URL, timeout=120)
                response.raise_for_status()
                part = f'{path}.{threading.get_ident()}.part'
                with open(part, 'wb') as f:
                    f.write(response.content)
                os.rename(part, path)
            with open(path) as f:
                land = json.load(f)['features']
            self.landmasses = []
            for feature in land:
                for rings in geo.polygons(feature['geometry']):
                    shape = {'type': 'Polygon', 'coordinates': rings}
                    self.landmasses.append((shape, geo.bbox(shape)))
        return self.landmasses

    def covering(self, samples, points):
        """Smallest extracts covering the sample points ([lon, lat])
        of the area around the route points ([lon, lat]).

        Samples at sea, or on a landmass without route points
        (an island the route can't reach by road), are skipped;
        the route points' own regions are always included.
        Points only covered by a region that is split into sub-regions
        are on a border gap: they are skipped as well,
        rather than adding a whole country.
        """
        index = self.load_index()
        lons = [p[0] for p in samples + points]
        lats = [p[1] for p in samples + points]
        west = min(lons) - LAND_NEAR * LAND_CELL
        north = max(lats) + LAND_NEAR * LAND_CELL
        width = math.ceil((max(lons) - west) / LAND_CELL) + LAND_NEAR + 1
        height = math.ceil((north - min(lats)) / LAND_CELL) + LAND_NEAR + 1
        east = west + width * LAND_CELL
        south = north - height * LAND_CELL
        shapes = [(shape, i + 1) for i, (shape, b) in enumerate(self.land())
                  if b[0] < east and b[2] > west
                  and b[1] < north and b[3] > south]
        grid = features.rasterize(
            shapes, out_shape=(height, width), dtype='int32',
            transform=transform.from_origin(west, north,
                                            LAND_CELL, LAND_CELL))

        def cell(lon, lat):
            return (int((north - lat) / LAND_CELL),
                    int((lon - west) / LAND_CELL))

        reachable = set()
        for lon, lat in points:
            row, col = cell(lon, lat)
            reachable.update(grid[row - LAND_NEAR:row + LAND_NEAR + 1,
                                  col - LAND_NEAR:col + LAND_NEAR + 1].flat)
        reachable.discard(0)
        chosen = set()
        for lon, lat in points + [s for s in samples
                                  if grid[cell(*s)] in reachable]:
            best = None
            for region, item in index.items():
                b = item['bbox']
                if (
                    b[0] <= lon <= b[2] and b[1] <= lat <= b[3]
                    and (best is None
                         or item['area'] < index[best]['area'])
                    and geo.in_geometry(lon, lat, item['geometry'])
                ):
                    best = region
            if best and not index[best]['split']:
                chosen.add(best)
        return sorted(chosen)

    def downloaded(self):
        """The downloaded extracts, with their place in Geofabrik's tree
        (continent, country, ...), size and date."""
        out = []
        for region in sorted(self.load_index()):
            path = self.raw(region)
            if not os.path.exists(path):
                continue
            out.append({
                'id': region,
                'path': self.path(region),
                'size_mb': os.path.getsize(path) >> 20,
                'downloaded': time.strftime(
                    '%Y-%m-%d', time.localtime(os.path.getmtime(path))),
            })
        return sorted(out, key=lambda e: e['path'])

    def raw(self, region):
        return os.path.join(self.dir, f'{region}.osm.pbf')

    def viewpoints(self, region):
        return os.path.join(self.dir, f'{region}.viewpoints.csv')

    def age(self, region):
        path = self.raw(region)
        if not os.path.exists(path):
            return None
        return time.time() - os.path.getmtime(path)

    def update(self, region, status):
        """Downloads one extract, with its viewpoints and scenic rasters.
        The extract only appears under its final name once complete."""
        index = self.load_index()
        part = os.path.join(self.dir, f'{region}.part.osm.pbf')
        status(f'downloading {region}')
        with requests.get(index[region]['url'], stream=True,
                          timeout=120) as response:
            response.raise_for_status()
            with open(part, 'wb') as f:
                for chunk in response.iter_content(1 << 20):
                    f.write(chunk)
        work = os.path.join(self.dir, f'{region}.work')
        os.makedirs(work, exist_ok=True)
        prepare.viewpoints(part, self.viewpoints(region), work)
        os.rmdir(work)
        status(f'building scenic rasters for {region}')
        rasters.ensure(self.data, index[region]['bbox'])
        os.rename(part, self.raw(region))
