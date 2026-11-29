import math

EARTH = 6371000


def distance(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = (math.sin(dp / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
    return 2 * EARTH * math.asin(math.sqrt(a))


def bearing(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = (math.cos(p1) * math.sin(p2)
         - math.sin(p1) * math.cos(p2) * math.cos(dl))
    return math.degrees(math.atan2(x, y)) % 360


def angle_diff(a, b):
    """Signed difference b - a in degrees, within -180..180."""
    return (b - a + 180) % 360 - 180


def in_ring(lon, lat, ring):
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and (
            lon < (xj - xi) * (lat - yi) / (yj - yi) + xi
        ):
            inside = not inside
        j = i
    return inside


def polygons(geometry):
    if geometry['type'] == 'Polygon':
        return [geometry['coordinates']]
    if geometry['type'] == 'MultiPolygon':
        return geometry['coordinates']
    return []


def in_geometry(lon, lat, geometry):
    for rings in polygons(geometry):
        if in_ring(lon, lat, rings[0]) and not any(
                in_ring(lon, lat, hole) for hole in rings[1:]):
            return True
    return False


def bbox(geometry):
    coords = [c for rings in polygons(geometry) for ring in rings
              for c in ring]
    if geometry['type'] == 'LineString':
        coords = geometry['coordinates']
    elif geometry['type'] == 'Point':
        coords = [geometry['coordinates']]
    elif geometry['type'] == 'MultiLineString':
        coords = [c for line in geometry['coordinates'] for c in line]
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    return min(lons), min(lats), max(lons), max(lats)


def expand(box, meters):
    min_lon, min_lat, max_lon, max_lat = box
    dlat = meters / 110540
    dlon = meters / (111320 * math.cos(math.radians((min_lat + max_lat) / 2)))
    return min_lon - dlon, min_lat - dlat, max_lon + dlon, max_lat + dlat


def segment_distance(lat, lon, a, b):
    """Meters from (lat, lon) to segment a-b, points as (lon, lat)."""
    kx = 111320 * math.cos(math.radians(lat))
    ax, ay = (a[0] - lon) * kx, (a[1] - lat) * 110540
    bx, by = (b[0] - lon) * kx, (b[1] - lat) * 110540
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0 if length == 0 else max(0, min(1, -(ax * dx + ay * dy) / length))
    return math.hypot(ax + t * dx, ay + t * dy)


def near_geometry(lat, lon, geometry, meters):
    """True if the point lies within `meters` of the geometry."""
    if geometry['type'] in ('Polygon', 'MultiPolygon'):
        if in_geometry(lon, lat, geometry):
            return True
        lines = [ring for rings in polygons(geometry) for ring in rings]
    elif geometry['type'] == 'LineString':
        lines = [geometry['coordinates']]
    elif geometry['type'] == 'MultiLineString':
        lines = geometry['coordinates']
    elif geometry['type'] == 'Point':
        c = geometry['coordinates']
        return distance(lat, lon, c[1], c[0]) <= meters
    else:
        return False
    return any(segment_distance(lat, lon, line[i], line[i + 1]) <= meters
               for line in lines for i in range(len(line) - 1))


def box_polygon(box):
    min_lon, min_lat, max_lon, max_lat = box
    return {
        'type': 'Polygon',
        'coordinates': [[
            [min_lon, min_lat],
            [max_lon, min_lat],
            [max_lon, max_lat],
            [min_lon, max_lat],
            [min_lon, min_lat],
        ]],
    }
