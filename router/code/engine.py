"""GraphHopper graphs: named sets of regions, built for a trip or in advance,
and a GraphHopper server process per graph in use,
started on demand and stopped when idle or when its memory is needed.
"""
import hashlib
import itertools
import json
import logging
import os
import re
import shutil
import string
import subprocess
import threading
import time

import requests

import prepare
from regions import Regions

GH = '/opt/graphhopper'
CLASSPATH = f'{GH}/graphhopper-web.jar:{GH}/router-ext.jar'
CONFIG = '/code/gh/config.yml'
MODEL = '/code/gh/moto.json'
# Server n listens on PORT + 2n, its admin connector on the port after it
PORT = 8989
IDLE = 3600
REFRESH = 30 * 86400
GB = 1 << 30
# Host memory GraphHopper leaves for everything else
RESERVE = 4 * GB

log = logging.getLogger('engine')


def profile_hash():
    """Hash of the GraphHopper config and server-side custom model,
    which a graph has to be built with to be loaded."""
    digest = hashlib.sha256()
    for path in (CONFIG, MODEL):
        with open(path, 'rb') as f:
            digest.update(f.read())
    return digest.hexdigest()[:16]


def available_memory():
    """Bytes the host can still hand out (MemAvailable)."""
    with open('/proc/meminfo') as f:
        for line in f:
            if line.startswith('MemAvailable:'):
                return int(line.split()[1]) * 1024
    raise RuntimeError('no MemAvailable in /proc/meminfo')


def rss(pid):
    """Resident memory of a process in bytes, 0 once it's gone."""
    try:
        with open(f'/proc/{pid}/status') as f:
            for line in f:
                if line.startswith('VmRSS:'):
                    return int(line.split()[1]) * 1024
    except FileNotFoundError:
        pass
    return 0


def dir_size(path):
    return sum(os.path.getsize(os.path.join(root, f))
               for root, _, files in os.walk(path) for f in files)


def clean(name):
    """A graph name usable as a folder name."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', ' ', str(name or ''))
    name = re.sub(r'\s+', ' ', name).strip().lstrip('.')
    if name.endswith('.new'):
        name = name[:-len('.new')]
    return name


class Busy(Exception):
    """The graph for the requested area is not available yet."""


class Server:
    """A GraphHopper server process serving one graph."""

    def __init__(self, key, port, heap, process):
        self.key = key
        self.port = port
        self.heap = heap
        self.process = process
        self.url = f'http://localhost:{port}'
        self.in_flight = 0
        self.last_used = time.time()
        self.starting = True
        self.stopping = False


class Engine:
    def __init__(self, data):
        self.data = data
        self.regions = Regions(data)
        self.graphs = os.path.join(data, 'graphs')
        os.makedirs(self.graphs, exist_ok=True)
        self.cond = threading.Condition()
        self.build_lock = threading.Lock()
        self.servers = {}
        # (heap, pid) of a running GraphHopper import
        self.importing = None
        self.jobs = {}
        self.errors = {}
        threading.Thread(target=self.idle_loop, daemon=True).start()

    def graph_dir(self, key):
        return os.path.join(self.graphs, key)

    def meta(self, key):
        path = os.path.join(self.graph_dir(key), 'meta.json')
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return json.load(f)

    def write_meta(self, folder, meta):
        with open(os.path.join(folder, 'meta.json'), 'w') as f:
            json.dump(meta, f)

    def names(self):
        return sorted(name for name in os.listdir(self.graphs)
                      if not name.endswith('.new') and self.meta(name))

    def status(self):
        with self.cond:
            now = time.time()
            running = {key: int(now - server.last_used)
                       for key, server in self.servers.items()}
            graphs = {}
            for name in self.names():
                meta = self.meta(name)
                graphs[name] = {
                    'regions': meta['regions'],
                    'built': time.strftime(
                        '%Y-%m-%d %H:%M', time.localtime(meta['built'])),
                    'used': time.strftime(
                        '%Y-%m-%d %H:%M', time.localtime(meta['used']))
                    if meta.get('used') else None,
                    'size_mb': dir_size(self.graph_dir(name)) >> 20,
                }
            return {
                'running': running,
                'builds': dict(self.jobs),
                'errors': dict(self.errors),
                'graphs': graphs,
            }

    def prebuild(self, name, regions):
        """Builds a graph for these Geofabrik regions in the background,
        so later trips within them don't wait."""
        name = clean(name)
        if not name:
            raise ValueError('a graph needs a name')
        index = self.regions.load_index()
        unknown = [r for r in regions if r not in index]
        if unknown or not regions:
            raise ValueError(f'unknown regions: {", ".join(unknown)}')
        self.start_build(name, sorted(set(regions)))
        return name

    def delete(self, name):
        with self.cond:
            if name in self.jobs:
                raise ValueError(f'{name} is being built')
            if not self.meta(name):
                raise ValueError(f'no graph {name}')
            if name in self.servers:
                self.stop(self.servers[name])
            shutil.rmtree(self.graph_dir(name))
            self.errors.pop(name, None)

    def use(self, regions, trip):
        """Makes GraphHopper serve a graph with the regions;
        raises Busy while that graph is being built.

        The smallest graph with all of them is used.
        Without one, a graph is built for the trip, under its name:
        an existing graph of that name is extended with the missing regions.
        """
        supersets = [name for name in self.names()
                     if set(regions) <= set(self.meta(name)['regions'])]
        if supersets:
            key = min(supersets,
                      key=lambda k: dir_size(self.graph_dir(k)))
            regions = self.meta(key)['regions']
        else:
            key = clean(trip) or '+'.join(regions)
            if self.meta(key):
                regions = sorted(set(regions)
                                 | set(self.meta(key)['regions']))
        meta = self.meta(key)
        if meta and not set(regions) <= set(meta['regions']):
            meta = None
        # GraphHopper refuses graphs built with another profile
        usable = meta and meta.get('profile') == profile_hash()
        if not usable or time.time() - meta['built'] > REFRESH:
            self.start_build(key, regions)
        if not usable:
            with self.cond:
                error = self.errors.get(key)
                job = self.jobs.get(key)
            if error:
                raise RuntimeError(f'building {key} failed: {error}')
            raise Busy(f'building the graph for {key}: {job}')
        with self.cond:
            self.ensure_running(key)
        return key

    def start_build(self, key, regions):
        with self.cond:
            if key in self.jobs:
                return
            self.jobs[key] = 'queued'
            self.errors.pop(key, None)
        threading.Thread(target=self.build, args=(key, regions),
                         daemon=True).start()

    def set_job(self, key, text):
        log.info('%s: %s', key, text)
        with self.cond:
            self.jobs[key] = text

    def build(self, key, regions):
        try:
            with self.build_lock:
                self.build_graph(key, regions)
        except Exception as e:
            log.exception('building %s failed', key)
            with self.cond:
                self.errors[key] = str(e)
        finally:
            with self.cond:
                self.jobs.pop(key, None)

    def build_graph(self, key, regions):
        def status(text):
            self.set_job(key, text)

        for region in regions:
            age = self.regions.age(region)
            if age is None or age > REFRESH:
                self.regions.update(region, status)
        final = self.graph_dir(key)
        tmp = final + '.new'
        shutil.rmtree(tmp, ignore_errors=True)
        os.makedirs(tmp)
        inputs = [self.regions.raw(r) for r in regions]
        source = inputs[0]
        if len(inputs) > 1:
            # Neighboring extracts share the objects along their border,
            # in different versions when downloaded on different days:
            # the time filter keeps the current one of each.
            status('merging extracts')
            merged = os.path.join(tmp, 'merged.osm.pbf')
            source = os.path.join(tmp, 'current.osm.pbf')
            subprocess.run(['osmium', 'merge', '--with-history', *inputs,
                            '-o', merged, '--no-progress'], check=True)
            subprocess.run(['osmium', 'time-filter', merged, '-o', source,
                            '--no-progress'], check=True)
            os.remove(merged)
        status('marking junctions')
        pbf = os.path.join(tmp, 'marked.osm.pbf')
        work = os.path.join(tmp, 'work')
        os.makedirs(work)
        prepare.mark(source, pbf, work)
        os.rmdir(work)
        if source.startswith(tmp):
            os.remove(source)
        with open(os.path.join(tmp, 'viewpoints.csv'), 'w') as out:
            for region in regions:
                with open(self.regions.viewpoints(region)) as f:
                    out.write(f.read())
        self.write_config(tmp, pbf, os.path.join(tmp, 'graph'))
        status('importing into GraphHopper')
        with self.cond:
            heap = min(2 * GB + 10 * sum(os.path.getsize(p) for p in inputs),
                       self.free_memory())
            command = ['java', f'-Xmx{heap >> 20}m', '-cp', CLASSPATH,
                       'router.RouterImport',
                       os.path.join(tmp, 'config.yml'),
                       os.path.join(self.data, 'rasters'),
                       os.path.join(tmp, 'viewpoints.csv')]
            process = subprocess.Popen(command)
            self.importing = (heap, process.pid)
        try:
            if process.wait():
                raise subprocess.CalledProcessError(process.returncode,
                                                    command)
        finally:
            with self.cond:
                self.importing = None
                self.cond.notify_all()
        os.remove(pbf)
        self.write_meta(tmp, {
            'regions': regions, 'built': time.time(),
            'used': (self.meta(key) or {}).get('used'),
            'profile': profile_hash()})
        with self.cond:
            restart = key in self.servers
            if restart:
                self.stop(self.servers[key])
            shutil.rmtree(final, ignore_errors=True)
            os.rename(tmp, final)
            self.write_config(final, '', os.path.join(final, 'graph'))
            if restart:
                self.ensure_running(key)
        status('done')

    def write_config(self, folder, pbf, graph):
        with open(CONFIG) as f:
            config = string.Template(f.read()).substitute(pbf=pbf,
                                                          graph=graph)
        with open(os.path.join(folder, 'config.yml'), 'w') as f:
            f.write(config)

    def free_memory(self):
        """Memory a new GraphHopper process can get: what the host has
        available, less RESERVE and what running GraphHopper processes
        can still grow into (lock held)."""
        processes = [(s.heap, s.process.pid) for s in self.servers.values()]
        if self.importing:
            processes.append(self.importing)
        growth = sum(max(0, heap - rss(pid)) for heap, pid in processes)
        return available_memory() - RESERVE - growth

    def ensure_running(self, key):
        """The server for the graph, started when needed: next to the
        running ones when memory allows, otherwise after stopping the
        least recently used idle ones (lock held)."""
        folder = self.graph_dir(key)
        heap = 1 * GB + 2 * dir_size(os.path.join(folder, 'graph'))
        while True:
            server = self.servers.get(key)
            if server and (server.starting or server.stopping):
                self.cond.wait(10)
                continue
            if server and server.process.poll() is None:
                return server
            if server:
                log.warning('GraphHopper for %s exited', key)
                del self.servers[key]
            idle = [s for s in self.servers.values()
                    if not (s.in_flight or s.starting or s.stopping)]
            if not self.servers or heap <= self.free_memory():
                break
            if idle:
                self.stop(min(idle, key=lambda s: s.last_used))
            else:
                self.cond.wait(10)
        used = {s.port for s in self.servers.values()}
        port = next(p for p in itertools.count(PORT, 2) if p not in used)
        log.info('starting GraphHopper for %s on port %d', key, port)
        server = Server(key, port, heap, subprocess.Popen([
            'java', f'-Xmx{heap >> 20}m',
            f'-Ddw.server.application_connectors[0].port={port}',
            f'-Ddw.server.admin_connectors[0].port={port + 1}',
            '-cp', CLASSPATH,
            'com.graphhopper.application.GraphHopperApplication',
            'server', os.path.join(folder, 'config.yml')]))
        self.servers[key] = server
        self.write_meta(folder, {**self.meta(key), 'used': time.time()})
        try:
            deadline = time.time() + 600
            while True:
                if server.process.poll() is not None:
                    raise RuntimeError('GraphHopper failed to start')
                try:
                    if requests.get(server.url + '/health', timeout=2).ok:
                        return server
                except (requests.ConnectionError, requests.Timeout):
                    pass
                if time.time() > deadline:
                    raise RuntimeError('GraphHopper did not start in time')
                self.cond.wait(1)
        except Exception:
            del self.servers[key]
            server.process.kill()
            server.process.wait()
            raise
        finally:
            server.starting = False
            self.cond.notify_all()

    def stop(self, server):
        """Stops a server once its running requests are done (lock held)."""
        server.stopping = True
        while server.in_flight or server.starting:
            self.cond.wait()
        if self.servers.get(server.key) is not server:
            return
        log.info('stopping GraphHopper for %s', server.key)
        server.process.terminate()
        try:
            server.process.wait(60)
        except subprocess.TimeoutExpired:
            server.process.kill()
            server.process.wait()
        del self.servers[server.key]
        self.cond.notify_all()

    def route(self, key, body):
        with self.cond:
            server = self.ensure_running(key)
            server.in_flight += 1
            server.last_used = time.time()
        try:
            response = requests.post(server.url + '/route', json=body,
                                     timeout=300)
            result = response.json()
            if not response.ok:
                raise ValueError(result.get('message', response.text))
            return result
        finally:
            with self.cond:
                server.in_flight -= 1
                server.last_used = time.time()
                self.cond.notify_all()

    def idle_loop(self):
        while True:
            time.sleep(60)
            with self.cond:
                for server in list(self.servers.values()):
                    if (
                        not (server.in_flight or server.starting
                             or server.stopping)
                        and time.time() - server.last_used > IDLE
                    ):
                        self.stop(server)
