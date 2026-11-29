"""Per-extract OSM preprocessing: junction node tags and viewpoints."""
import math
import os
import subprocess
from array import array

import numpy as np
import osmium

RANKS = {
    'motorway': 7,
    'trunk': 6,
    'primary': 5,
    'secondary': 4,
    'tertiary': 3,
    'unclassified': 2,
    'residential': 2,
    'living_street': 2,
    'road': 2,
}
# GraphHopper only keeps the tags of nodes having one of these keys
NODE_KEYS = ('barrier', 'highway', 'railway', 'crossing', 'ford')
SIGNAL_RADIUS = 50
SIGNAL_CELL = 0.001


def rank(highway):
    """Ranks match JunctionParser.java. Slip roads rank as minor roads:
    traffic on them yields to the road they join."""
    if highway.endswith('_link'):
        return 1
    return RANKS.get(highway, 0)


def osmium_cmd(*args):
    subprocess.run(['osmium', *args, '--overwrite', '--no-progress'],
                   check=True)


def junctions(pbf, work):
    """Returns (node ids, tag dicts) for nodes where 3+ road arms meet."""
    roads = os.path.join(work, 'roads.osm.pbf')
    filters = ','.join([*RANKS, *(f'{k}_link' for k in
                                  ('motorway', 'trunk', 'primary',
                                   'secondary', 'tertiary'))])
    osmium_cmd('tags-filter', pbf, f'w/highway={filters}', '-R',
               '-o', roads)
    ids = array('q')
    ranks = array('b')
    round_ids = array('q')
    for way in osmium.FileProcessor(roads, osmium.osm.WAY):
        r = rank(way.tags.get('highway', ''))
        refs = [n.ref for n in way.nodes]
        if len(refs) < 2:
            continue
        ids.append(refs[0])
        ranks.append(r)
        ids.append(refs[-1])
        ranks.append(r)
        for ref in refs[1:-1]:
            ids.extend((ref, ref))
            ranks.extend((r, r))
        if way.tags.get('junction') in ('roundabout', 'circular'):
            round_ids.extend(refs)
    os.remove(roads)
    ids = np.frombuffer(ids, dtype=np.int64)
    ranks = np.frombuffer(ranks, dtype=np.int8)
    order = np.lexsort((-ranks, ids))
    ids, ranks = ids[order], ranks[order]
    starts = np.flatnonzero(np.r_[True, ids[1:] != ids[:-1]])
    counts = np.diff(np.r_[starts, len(ids)])
    keep = counts >= 3
    round_set = set(np.frombuffer(round_ids, dtype=np.int64).tolist())
    result = {}
    for start, count in zip(starts[keep], counts[keep]):
        node = int(ids[start])
        tags = {
            'router:arms': str(count),
            'router:ranks': ','.join(
                str(r) for r in ranks[start:start + count]),
        }
        if node in round_set:
            tags['router:round'] = 'yes'
        result[node] = tags
    return result


def mark(pbf, out, work):
    """Writes `out`: `pbf` with junction tags added to junction nodes,
    and router:atjunction on traffic signals within SIGNAL_RADIUS of one."""
    marks = junctions(pbf, work)
    id_file = os.path.join(work, 'junctions.txt')
    with open(id_file, 'w') as f:
        f.writelines(f'n{node}\n' for node in marks)
    nodes = os.path.join(work, 'junctions.osm.pbf')
    osmium_cmd('getid', pbf, '-i', id_file, '-o', nodes)
    signal_file = os.path.join(work, 'signals.osm.pbf')
    osmium_cmd('tags-filter', pbf, 'n/highway=traffic_signals',
               '-o', signal_file)

    signals = {}
    grid = {}
    for node in osmium.FileProcessor(signal_file, osmium.osm.NODE):
        if node.tags.get('highway') == 'traffic_signals':
            signals[node.id] = copy(node)
            loc = node.location
            grid.setdefault(cell(loc.lat, loc.lon), []).append(
                (node.id, loc.lat, loc.lon))
    at_junction = set()
    junction_nodes = []
    for node in osmium.FileProcessor(nodes, osmium.osm.NODE):
        loc = node.location
        row, col = cell(loc.lat, loc.lon)
        kx = 111320 * math.cos(math.radians(loc.lat))
        for r in (row - 1, row, row + 1):
            for c in (col - 1, col, col + 1):
                for sid, lat, lon in grid.get((r, c), ()):
                    if math.hypot((lat - loc.lat) * 110540,
                                  (lon - loc.lon) * kx) <= SIGNAL_RADIUS:
                        marks[node.id]['router:sig'] = 'yes'
                        at_junction.add(sid)
        junction_nodes.append(copy(node))

    changes = os.path.join(work, 'junctions.osc.gz')
    if os.path.exists(changes):
        os.remove(changes)
    writer = osmium.SimpleWriter(changes)
    for node in junction_nodes:
        node.tags.update(marks[node.id])
        if node.id in at_junction:
            node.tags['router:atjunction'] = 'yes'
            at_junction.discard(node.id)
        if not any(k in node.tags for k in NODE_KEYS):
            node.tags['highway'] = 'router_junction'
        writer.add_node(node)
    for sid in at_junction:
        node = signals[sid]
        node.tags['router:atjunction'] = 'yes'
        writer.add_node(node)
    writer.close()
    osmium_cmd('apply-changes', pbf, changes, '-o', out)
    for path in (id_file, nodes, signal_file, changes):
        os.remove(path)


def copy(node):
    """Mutable copy with a bumped version, so apply-changes replaces it."""
    return osmium.osm.mutable.Node(
        id=node.id, version=node.version + 1,
        location=(node.location.lon, node.location.lat),
        tags=dict(node.tags))


def cell(lat, lon):
    return int(lat // SIGNAL_CELL), int(lon // SIGNAL_CELL)


def viewpoints(pbf, out, work):
    points = os.path.join(work, 'viewpoints.osm.pbf')
    osmium_cmd('tags-filter', pbf, 'nwr/tourism=viewpoint', '-o', points)
    with open(out, 'w') as f:
        for obj in osmium.FileProcessor(points, osmium.osm.NODE):
            if obj.tags.get('tourism') == 'viewpoint':
                f.write(f'{obj.location.lat:.6f},{obj.location.lon:.6f}\n')
    os.remove(points)
