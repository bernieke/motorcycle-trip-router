// Tools of the router MCP: forwarding to the router API,
// and keeping planned routes in memory until they are saved.
'use strict';

const crypto = require('crypto');
const fs = require('fs');
const path = require('path');

const gpx = require('./gpx');

const ROUTER_URL = (process.env.ROUTER_URL || '').replace(/\/+$/, '');
const GPX_DIR = process.env.GPX_DIR || '.';
const DMD_HUB = process.env.DMD_HUB_INTEGRATION === 'true';
const DMD_HUB_ACCOUNT = process.env.DMD_HUB_ACCOUNT || null;
const TIMEOUT_MS = 15 * 60 * 1000;

// route_id -> {name, points, polyline, waypoints, apiRouteId}
const routes = new Map();
// names (paths in the routes folder without .gpx) the rider confirmed
const confirmed = new Set();

const point = {
  type: 'object',
  description: 'Either lat/lon or a query to geocode. The start, the end ' +
    'and stops become waypoints in the GPX; another point only with a ' +
    'name (a place the route goes to, which makes it a hard point): leave ' +
    'name out of soft points. A place only to be marked, without routing ' +
    'to it, goes in marks instead. note becomes the waypoint\'s ' +
    'description (opening hours, phone), stop_minutes is the time spent ' +
    'there (lunch: 60), place_id (from find_places) lets check_route ' +
    'recheck its opening hours.',
  properties: {
    lat: {type: 'number'},
    lon: {type: 'number'},
    query: {type: 'string'},
    name: {type: 'string'},
    note: {type: 'string'},
    stop_minutes: {type: 'number'},
    place_id: {type: 'string'},
    soft: {type: 'boolean',
           description: 'Via point that only shapes the route (one you ' +
             'picked yourself): the route passes within radius_km of it ' +
             'instead of through it. Without soft, the route goes through ' +
             'the point exactly.'},
    radius_km: {type: 'number',
                description: 'For a soft point: how far the route may ' +
                  'pass from it (default 2)'},
  },
};

const TOOLS = [
  {
    name: 'plan_route',
    description:
      'Plan a scenic motorcycle route on the router service. Returns a ' +
      'route_id and a summary: km per speed limit and road class, arrival ' +
      'times at every point, junction stops (traffic signals, busy ' +
      'crossings, yields, turns), smooth-curve and scenic scores (0-15), ' +
      'side quests (leaving a road and rejoining it shortly after), sun ' +
      '(darkness, sun in the eyes), a trace every 10 km and optionally ' +
      'Google traffic for the planned times. Nothing is saved: use ' +
      'save_route. Status "building" means the map for that area is being ' +
      'prepared: call again later. Restricted roads (motorways, roads ' +
      'above max_speed, trunk roads) are only ridden inside allow areas: ' +
      'when a route over trunk roads or roads above max_speed is much ' +
      'faster, the summary has restricted_shortcut, and when there is no ' +
      'route at all without restricted roads, motorways included, the ' +
      'status is "restricted"; both list the stretches with the allow ' +
      'areas that would permit them.',
    inputSchema: {
      type: 'object',
      required: ['points'],
      properties: {
        points: {
          type: 'array', items: point,
          description: 'Start, via points in order, destination. A single ' +
            'point with round_trip makes a loop.',
        },
        marks: {
          type: 'array',
          description: 'Places only marked in the GPX, without routing to ' +
            'them: the route stays the same, and summary.marks gives the ' +
            'km where the route passes closest and how far off it they are.',
          items: {
            type: 'object',
            required: ['name'],
            properties: {
              lat: {type: 'number'},
              lon: {type: 'number'},
              query: {type: 'string'},
              name: {type: 'string'},
              note: {type: 'string',
                     description: 'The waypoint\'s description'},
            },
          },
        },
        round_trip: {
          type: 'object',
          description: 'Loop from the single start point. The result ' +
            'length is approximate: adjust distance_km and compare.',
          properties: {
            distance_km: {type: 'number'},
            heading: {type: 'number',
                      description: 'Initial direction, degrees from north'},
            seed: {type: 'integer',
                   description: 'Change for a different loop'},
          },
          required: ['distance_km'],
        },
        depart: {type: 'string',
                 description: 'Departure, the local time at the start, ' +
                   'ISO without timezone (2027-05-01T09:30), or "now". ' +
                   'All times in the result are local times there.'},
        offroad: {type: 'string', enum: ['avoid', 'allow', 'prefer'],
                  description: 'Unpaved roads and tracks (default avoid)'},
        prefs: {
          type: 'object',
          description:
            'Overrides of routing weights. Speed limits in km/h (defaults ' +
            'in router_status limits): max_speed (roads above it are ' +
            'restricted), prefer_max_speed (roads above it get fast). ' +
            'Priority factors (lower avoids more): motorway (0 restricts ' +
            'them), trunk (trunk roads outside allow areas, 0.05), fast ' +
            '(roads above prefer_max_speed, 0.8), fifty (<55 km/h, 0.6), ' +
            'primary (0.7), minor (residential/service, 0.5), unclassified ' +
            '(small numberless roads, 0.65), city (0.3), residential (0.6), ' +
            'rush (busy urban roads in rush hour, 0.3), sharp (sharp bends, ' +
            '0.8), signals (signals mid-road, 0.7), avoid (avoid areas, ' +
            '0.1), unpaved (offroad avoid, 0.02), offroad (offroad prefer, ' +
            '1.5). Bonus weights: sweep (smooth curves, 0.12, max 0.2), ' +
            'scenic (0.12, max 0.2), hills (0.06, max 0.1). Turn penalties ' +
            'in seconds: red_light 90, busy_cross 240, busy_yield 60, yield ' +
            '25, turn 25, hairpin 45. distance_influence (15): lower allows ' +
            'longer detours. Town penalties do not apply within 3 km of the ' +
            'route\'s own points.',
          additionalProperties: {type: 'number'},
        },
        avoid: {
          type: 'array',
          description: 'Areas to avoid: {"bbox": [minLon, minLat, maxLon, ' +
            'maxLat]} or a GeoJSON Polygon, optional "factor" (0 blocks).',
          items: {type: 'object'},
        },
        allow: {
          type: 'array',
          description: 'Areas where restricted roads may be ridden, only ' +
            'with the rider\'s permission: the allow areas of the stretches ' +
            'in restricted_shortcut or a "restricted" result, or ' +
            '{"bbox": [minLon, minLat, maxLon, maxLat]}.',
          items: {type: 'object'},
        },
        rush: {type: 'boolean',
               description: 'Force rush-hour rules on/off (default: ' +
                 'automatic from the riding times)'},
        traffic: {type: 'boolean',
                  description: 'Also check Google traffic at the planned ' +
                    'times (about one request per 25 km, 5000 free a month)'},
        name: {type: 'string', description: 'Route name'},
        trip: {type: 'string',
               description: 'Trip name, the same for every day of a ' +
                 'trip: when no map graph covers the area yet, one is ' +
                 'built under this name (default: name)'},
      },
    },
  },
  {
    name: 'find_places',
    description:
      'Find places (restaurants, cafés, fuel, ...) along a stretch of a ' +
      'planned or loaded route, with rating, website, how far off the ' +
      'route, the ' +
      'arrival time and whether they are open then (holidays and ' +
      'exceptions only within the coming week). Costs one Google request ' +
      '(1000 free a month). Needs the router\'s Google API key ' +
      '(router_status features.places).',
    inputSchema: {
      type: 'object',
      required: ['route_id', 'from_km', 'to_km', 'query'],
      properties: {
        route_id: {type: 'string'},
        from_km: {type: 'number'},
        to_km: {type: 'number'},
        query: {type: 'string',
                description: 'For example "restaurant" or "brasserie"'},
        included_type: {type: 'string',
                         description: 'Google place type, e.g. restaurant'},
        stop_minutes: {type: 'number',
                       description: 'Planned stay, to check it stays open'},
        depart: {type: 'string',
                 description: 'For a loaded route (required there): ' +
                   'departure, the local time at the start, ISO without ' +
                   'timezone, to estimate arrival times'},
        average_kmh: {type: 'number',
                      description: 'For a loaded route: average riding ' +
                        'speed for the arrival times (default 55)'},
      },
    },
  },
  {
    name: 'name_trip',
    description:
      'Have the rider confirm the name of the trip, once, before planning ' +
      'it: the GPX file name in the routes folder (it says when that file ' +
      'exists), and the trip name for plan_route. The rider can change it; ' +
      'use the name this returns.',
    inputSchema: {
      type: 'object',
      required: ['name'],
      properties: {
        name: {type: 'string',
               description: 'Proposed name: the file name without .gpx, ' +
                 'in a subfolder of the routes folder as "folder/name"'},
        name_confirmed: {
          type: 'boolean',
          description: 'Only when the client cannot ask the rider itself: ' +
            'true after the rider confirmed this exact name in the chat.',
        },
      },
    },
  },
  {
    name: 'save_route',
    description:
      'Save planned or loaded routes as "<name>.gpx" in the routes folder, ' +
      'under the name the rider confirmed with name_trip, without asking ' +
      'again (a name with a folder saves in that subfolder). Several ' +
      'routes (the days of a trip, in order) become one file with a track ' +
      '"<name> (day N)" per day, without the folder. Returns where each day ' +
      'starts and ends, to check the order, and with the DMD HUB ' +
      'integration on, what to upload there (dmd).',
    inputSchema: {
      type: 'object',
      required: ['name', 'route_ids'],
      properties: {
        name: {type: 'string', description: 'The confirmed name'},
        route_ids: {type: 'array', items: {type: 'string'},
                    description: 'One per day, in order: to change one ' +
                      'day of a saved trip, load_route the file and pass ' +
                      'the other days\' route_ids unchanged'},
      },
    },
  },
  {
    name: 'load_route',
    description:
      'Load a route for checking, saving or re-uploading: a GPX file from ' +
      'the routes folder (path relative to it), or a file read from ' +
      'DMD HUB (name, tracks, waypoints, as download.js returns them). ' +
      'Returns a route_id per day (track). A file from the routes folder ' +
      'returns its name for save_route (with its subfolder), already ' +
      'confirmed (name_confirmed): no name_trip needed.',
    inputSchema: {
      type: 'object',
      properties: {
        path: {type: 'string'},
        name: {type: 'string'},
        tracks: {type: 'array',
                 items: {type: 'object',
                         properties: {name: {type: 'string'},
                                      polyline: {type: 'string'}}}},
        waypoints: {type: 'array', items: {type: 'object'}},
      },
    },
  },
  {
    name: 'check_route',
    description:
      'Check a route for expected traffic delays (Google), roadworks and ' +
      'closures (GIPOD for Flanders, Trafiroutes for Wallonia, TomTom), ' +
      'sun, and the opening hours of its stops (waypoints with a place_id ' +
      'or stop_minutes) at the time they are reached, for a departure ' +
      '"now" (live traffic) or a planned time. Without the router\'s ' +
      'Google or TomTom key, those parts say they were skipped.',
    inputSchema: {
      type: 'object',
      properties: {
        route_id: {type: 'string'},
        path: {type: 'string',
               description: 'GPX file, relative to the routes folder'},
        day: {type: 'integer',
              description: 'With path: the day (track) of a multi-day ' +
                'trip to check'},
        depart: {type: 'string',
                 description: '"now" (default), or the local time at the ' +
                   'start, ISO without timezone'},
        average_kmh: {type: 'number',
                      description: 'Average riding speed to estimate ' +
                        'passing times (default 55)'},
      },
    },
  },
  {
    name: 'geocode',
    description: 'Find coordinates for a place name or address.',
    inputSchema: {
      type: 'object',
      required: ['query'],
      properties: {query: {type: 'string'}},
    },
  },
  {
    name: 'router_status',
    description: 'Router service state: running graphs, graph builds in ' +
      'progress and their errors, available graphs, features (whether ' +
      'it has the Google API key for places and traffic, which roadworks ' +
      'sources), its default speed limits, whether the DMD HUB ' +
      'integration is on (dmd_hub_integration), and the account to sign ' +
      'in to DMD HUB with (dmd_hub_account, when set).',
    inputSchema: {type: 'object', properties: {}},
  },
];

async function api(method, route, body) {
  const response = await fetch(ROUTER_URL + route, {
    method,
    headers: body ? {'Content-Type': 'application/json'} : {},
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(TIMEOUT_MS),
  });
  const text = await response.text();
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error(`router returned ${response.status}: ${text}`);
  }
  if (!response.ok && response.status !== 202) {
    throw new Error(data.message || `router returned ${response.status}`);
  }
  return data;
}

function remember(route) {
  const id = crypto.randomBytes(4).toString('hex');
  routes.set(id, route);
  return id;
}

function route(id) {
  const found = routes.get(id);
  if (!found) {
    throw new Error(`unknown route_id ${id}: plan or load it again`);
  }
  return found;
}

function inFolder(file) {
  return path.resolve(GPX_DIR, file);
}

/** File name: no path separators or characters filesystems refuse. */
function clean(name) {
  return String(name).replace(/[\\/:*?"<>|\x00-\x1f]+/g, ' ')
    .replace(/\s+/g, ' ').trim();
}

/** The file a trip of this name is saved as: the name is a path in the
 *  routes folder without .gpx ("2027-02 Kerala/day 1"), the title its
 *  last part. */
function target(name) {
  const parts = String(name).replace(/\.gpx$/i, '').split('/').map(clean)
    .filter(Boolean);
  if (!parts.length) throw new Error('empty name');
  if (parts.some((p) => /^\.+$/.test(p))) {
    throw new Error(`"${name}" leaves the routes folder`);
  }
  const relative = `${parts.join('/')}.gpx`;
  return {name: parts.join('/'), title: parts.at(-1), relative,
          exists: fs.existsSync(inFolder(relative))};
}

/** Remembers a name the rider confirmed, for every later save. */
function confirm(name) {
  const t = target(name);
  confirmed.add(t.name);
  return {name: t.name, file: t.relative, exists: t.exists,
          use: 'this name as trip in plan_route and as name in save_route'};
}

function save(name, routeIds) {
  const t = target(name);
  if (!confirmed.has(t.name)) {
    throw new Error(`the rider hasn't confirmed the name "${t.name}": ` +
                    'call name_trip first');
  }
  if (!routeIds.length) throw new Error('no route_ids');
  routeIds.forEach(route);
  const days = routeIds.map((id, i) => ({
    ...route(id),
    name: routeIds.length > 1 ? `${t.title} (day ${i + 1})` : t.title,
  }));
  fs.mkdirSync(path.dirname(inFolder(t.relative)), {recursive: true});
  fs.writeFileSync(inFolder(t.relative), gpx.build(t.title, days));
  return {
    saved: inFolder(t.relative),
    replaced: t.exists,
    // to check the order: where each day starts and ends
    days: days.map((d, i) => ({
      day: i + 1,
      from: d.waypoints.length ? d.waypoints[0].name : null,
      to: d.waypoints.length ? d.waypoints[d.waypoints.length - 1].name :
        null,
    })),
    ...(DMD_HUB ? {dmd: {
      title: t.title,
      tracks: days.map((d) => ({name: d.name, polyline: d.polyline})),
      waypoints: gpx.tripWaypoints(days),
    }} : {}),
  };
}

/** Remembers every day of a parsed GPX, as load_route returns them. */
function rememberDays(name, parsed) {
  if (!parsed.tracks.length) throw new Error('no track or route points');
  return {
    name,
    days: parsed.tracks.map((_, i) => {
      const d = gpx.day(parsed, i + 1);
      const id = remember({...d, name: d.name || name,
                           polyline: gpx.encode(gpx.simplify(d.points))});
      return {day: i + 1, route_id: id, name: d.name,
              points: d.points.length, waypoints: d.waypoints.length};
    }),
  };
}

async function call(name, args) {
  if (name === 'plan_route') {
    const result = await api('POST', '/plan', args);
    if (result.status !== 'ok') return result;
    const planned = gpx.day(gpx.parse(result.gpx), 1);
    const id = remember({
      name: args.name || 'route',
      points: planned.points,
      polyline: result.polyline,
      waypoints: planned.waypoints,
      apiRouteId: result.route_id,
    });
    return {route_id: id, summary: result.summary};
  }
  if (name === 'find_places') {
    const found = route(args.route_id);
    if (found.apiRouteId) {
      return api('POST', '/places', {...args, route_id: found.apiRouteId});
    }
    return api('POST', '/places', {
      ...args, route_id: undefined, polyline: found.polyline,
      waypoints: found.waypoints});
  }
  if (name === 'load_route') {
    if (args.path) {
      const file = inFolder(args.path);
      const loaded = rememberDays(
        path.basename(file, '.gpx'),
        gpx.parse(fs.readFileSync(file, 'utf8')));
      const relative = path.relative(path.resolve(GPX_DIR), file);
      if (!relative.startsWith('..')) {
        const t = target(relative);
        loaded.name = t.name;
        // saving under this name replaces this very file
        if (inFolder(t.relative) === file) {
          confirmed.add(t.name);
          loaded.name_confirmed = true;
        }
      }
      return loaded;
    }
    if (args.tracks) {
      const tracks = args.tracks.map((t) => ({
        name: t.name, points: gpx.decode(t.polyline)}));
      return rememberDays(args.name || 'route', {
        tracks, waypoints: gpx.assignDays(tracks, args.waypoints || [])});
    }
    throw new Error('give a path, or tracks read from DMD HUB');
  }
  if (name === 'check_route') {
    let checked;
    if (args.route_id) {
      checked = route(args.route_id);
    } else if (args.path) {
      const parsed = gpx.parse(fs.readFileSync(inFolder(args.path), 'utf8'));
      const n = args.day || 1;
      if (!args.day && parsed.tracks.length > 1) {
        throw new Error(`this trip has ${parsed.tracks.length} days: ` +
                        'give the day to check');
      }
      if (n > parsed.tracks.length) {
        throw new Error(`this file has ${parsed.tracks.length} day(s)`);
      }
      const d = gpx.day(parsed, n);
      checked = {polyline: gpx.encode(gpx.simplify(d.points)),
                 waypoints: d.waypoints};
    } else {
      throw new Error('give a route_id or a path');
    }
    return api('POST', '/check', {
      depart: args.depart || 'now', average_kmh: args.average_kmh,
      polyline: checked.polyline, waypoints: checked.waypoints});
  }
  if (name === 'geocode') {
    return api('GET', '/geocode?q=' + encodeURIComponent(args.query));
  }
  if (name === 'save_route') return save(args.name, args.route_ids || []);
  if (name === 'router_status') {
    return {...await api('GET', '/status'), dmd_hub_integration: DMD_HUB,
            ...(DMD_HUB && DMD_HUB_ACCOUNT ?
              {dmd_hub_account: DMD_HUB_ACCOUNT} : {})};
  }
  throw new Error(`unknown tool ${name}`);
}

module.exports = {TOOLS, call, target, confirm};
