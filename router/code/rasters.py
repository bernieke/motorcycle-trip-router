"""Scenic raster tiles, format described in
graphhopper-extension/router/Rasters.java.

Sources: ESA WorldCover 2021 (10 m land cover, CC BY 4.0)
and Copernicus DEM GLO-90.
"""
import math
import os

import numpy as np
import rasterio
import requests
from rasterio.windows import from_bounds
from scipy import ndimage

SIZE = 1200
WORLDCOVER = ('https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/'
              '2021/map/ESA_WorldCover_10m_2021_v200_{}_Map.tif')
DEM = ('https://copernicus-dem-90m.s3.amazonaws.com/'
       'Copernicus_DSM_COG_30_{0}_DEM/Copernicus_DSM_COG_30_{0}_DEM.tif')
TREE, BUILT, WATER = 10, 50, 80


def ns(lat):
    return f'{"S" if lat < 0 else "N"}{abs(lat):02d}'


def ew(lon):
    return f'{"W" if lon < 0 else "E"}{abs(lon):03d}'


def tile_name(lat, lon):
    return f'{ns(lat)}{ew(lon)}.bin'


def download(url, path):
    """Downloads once; returns None when the source has no tile (sea)."""
    if os.path.exists(path):
        return path
    if os.path.exists(path + '.missing'):
        return None
    response = requests.get(url, stream=True, timeout=60)
    if response.status_code in (403, 404):
        open(path + '.missing', 'w').close()
        return None
    response.raise_for_status()
    part = f'{path}.{os.getpid()}.part'
    with open(part, 'wb') as f:
        for chunk in response.iter_content(1 << 20):
            f.write(chunk)
    os.rename(part, path)
    return path


def land_cover(sources, lat, lon):
    """Fractions (tree, built, water) per cell, from the 3x3 degree tile."""
    lat3, lon3 = lat // 3 * 3, lon // 3 * 3
    name = f'{ns(lat3)}{ew(lon3)}'
    path = download(WORLDCOVER.format(name),
                    os.path.join(sources, f'worldcover_{name}.tif'))
    if path is None:
        return None
    with rasterio.open(path) as src:
        window = from_bounds(lon, lat, lon + 1, lat + 1, src.transform)
        data = src.read(1, window=window, out_shape=(SIZE * 10, SIZE * 10))
    blocks = data.reshape(SIZE, 10, SIZE, 10)
    return [(blocks == cls).mean(axis=(1, 3)) for cls in (TREE, BUILT, WATER)]


def elevation(sources, lat, lon):
    name = f'{ns(lat)}_00_{ew(lon)}_00'
    path = download(DEM.format(name), os.path.join(sources, f'dem_{name}.tif'))
    if path is None:
        return None
    with rasterio.open(path) as src:
        data = src.read(1).astype(np.float32)
    rows = (np.arange(SIZE) * data.shape[0] // SIZE)
    cols = (np.arange(SIZE) * data.shape[1] // SIZE)
    return data[np.ix_(rows, cols)]


def to_byte(values, full):
    return np.clip(values / full * 255, 0, 255).astype(np.uint8)


def build_tile(sources, path, lat, lon):
    cover = land_cover(sources, lat, lon)
    dem = elevation(sources, lat, lon)
    if cover is None and dem is None:
        open(path, 'w').close()
        return
    planes = np.zeros((5, SIZE, SIZE), dtype=np.uint8)
    cell_y = 111320 / SIZE
    cell_x = cell_y * math.cos(math.radians(lat + 0.5))
    if cover is not None:
        tree, built, water = cover
        planes[0] = to_byte(ndimage.uniform_filter(tree, 3), 1)
        planes[4] = to_byte(ndimage.uniform_filter(built, 3), 1)
        if (water > 0.3).any():
            dist = ndimage.distance_transform_edt(
                water <= 0.3, sampling=(cell_y, cell_x))
            planes[1] = to_byte(1000 - np.maximum(dist, 150), 850)
    if dem is not None:
        relief = (ndimage.maximum_filter(dem, 21)
                  - ndimage.minimum_filter(dem, 21))
        planes[2] = to_byte(relief, 300)
        planes[3] = to_byte(dem - ndimage.uniform_filter(dem, 33), 80)
    part = f'{path}.{os.getpid()}.part'
    planes.tofile(part)
    os.rename(part, path)


def ensure(data, bbox):
    """Builds the missing tiles for bbox (min_lon, min_lat, max_lon, max_lat).
    """
    sources = os.path.join(data, 'sources')
    tiles = os.path.join(data, 'rasters')
    os.makedirs(sources, exist_ok=True)
    os.makedirs(tiles, exist_ok=True)
    min_lon, min_lat, max_lon, max_lat = bbox
    for lat in range(math.floor(min_lat), math.ceil(max_lat)):
        for lon in range(math.floor(min_lon), math.ceil(max_lon)):
            path = os.path.join(tiles, tile_name(lat, lon))
            if not os.path.exists(path):
                build_tile(sources, path, lat, lon)
