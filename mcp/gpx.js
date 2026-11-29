// GPX reading and writing, and Google encoded polylines
// (the compact form routes travel in to DMD and back).
'use strict';

function escape(text) {
  return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function unescape(text) {
  return String(text).replace(/&lt;/g, '<').replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"').replace(/&apos;/g, "'").replace(/&amp;/g, '&');
}

// The overnight stop ends one day and starts the next:
// written once, as the end of its day, when the two lie this close
const SAME_PLACE_M = 100;

function coordinates(tag) {
  const lat = tag.match(/lat="([-0-9.]+)"/);
  const lon = tag.match(/lon="([-0-9.]+)"/);
  return [parseFloat(lon[1]), parseFloat(lat[1])];
}

function distance(a, b) {
  const kx = 111320 * Math.cos(a[1] * Math.PI / 180);
  return Math.hypot((a[0] - b[0]) * kx, (a[1] - b[1]) * 110540);
}

function tagText(text, tag) {
  const m = text.match(new RegExp(`<${tag}>([\\s\\S]*?)</${tag}>`));
  return m ? unescape(m[1]) : '';
}

/** [lon, lat] or [lon, lat, ele] of every <tag> point in the text. */
function points(text, tag) {
  const pattern = new RegExp(
    `<${tag}\\b([^>]*?)(?:/>|>([\\s\\S]*?)</${tag}>)`, 'g');
  return [...text.matchAll(pattern)].map((m) => {
    const p = coordinates(m[1]);
    const ele = (m[2] || '').match(/<ele>([-0-9.]+)<\/ele>/);
    return ele ? [...p, parseFloat(ele[1])] : p;
  });
}

/** Stop details (place_id, stop_minutes) and day of a waypoint's <cmt>. */
function stopFields(cmt) {
  const fields = {};
  for (const part of String(cmt || '').split(';')) {
    const [key, value] = part.split('=').map((s) => (s || '').trim());
    if (key === 'place_id' && value) fields.place_id = value;
    if (key === 'stop_minutes' && value) fields.stop_minutes = Number(value);
    if (key === 'day' && value) fields.day = Number(value);
  }
  return fields;
}

function stopComment(w) {
  const parts = ['place_id', 'stop_minutes', 'day']
    .filter((k) => w[k]).map((k) => `${k}=${w[k]}`);
  return parts.length ? `<cmt>${escape(parts.join(';'))}</cmt>` : '';
}

/** Gives every waypoint without a day the day of the nearest track. */
function assignDays(tracks, waypoints) {
  for (const w of waypoints) {
    if (w.day && w.day <= tracks.length) continue;
    let best = Infinity;
    tracks.forEach((t, i) => {
      for (const p of t.points) {
        const d = distance(p, [w.lon, w.lat]);
        if (d < best) {
          best = d;
          w.day = i + 1;
        }
      }
    });
  }
  return waypoints;
}

/** Tracks ({name, points}) and waypoints of a GPX text,
 *  each waypoint with the day (track number, from 1) it belongs to.
 *  A file without tracks gives its routes as tracks. */
function parse(text) {
  let tracks = [...text.matchAll(/<trk\b[^>]*>([\s\S]*?)<\/trk>/g)]
    .map((m) => ({name: tagText(m[1].split('<trkseg')[0], 'name'),
                  points: points(m[1], 'trkpt')}));
  if (!tracks.length) {
    tracks = [...text.matchAll(/<rte\b[^>]*>([\s\S]*?)<\/rte>/g)]
      .map((m) => ({name: tagText(m[1].split('<rtept')[0], 'name'),
                    points: points(m[1], 'rtept')}));
  }
  tracks = tracks.filter((t) => t.points.length);
  const waypoints = [...text.matchAll(/<wpt\b([^>]*)>([\s\S]*?)<\/wpt>/g)]
    .map((m) => {
      const [lon, lat] = coordinates(m[1]);
      const desc = m[2].match(/<desc>([\s\S]*?)<\/desc>/);
      return {lat, lon, name: tagText(m[2], 'name'),
              ...(desc ? {note: unescape(desc[1])} : {}),
              ...stopFields(tagText(m[2], 'cmt'))};
    });
  return {tracks, waypoints: assignDays(tracks, waypoints)};
}

/** The waypoints of all days, each with its day when there are several,
 *  the overnight stop only once. */
function tripWaypoints(days) {
  const out = [];
  days.forEach((day, i) => {
    const previous = i ? days[i - 1].waypoints.at(-1) : null;
    day.waypoints.forEach((w, k) => {
      if (
        k === 0 && previous && previous.name === w.name &&
        distance([previous.lon, previous.lat], [w.lon, w.lat]) < SAME_PLACE_M
      ) {
        return;
      }
      const {day: _, ...rest} = w;
      out.push(days.length > 1 ? {...rest, day: i + 1} : rest);
    });
  });
  return out;
}

/** GPX with one track per day ({name, points, waypoints}),
 *  the waypoints first. */
function build(name, days) {
  const lines = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<gpx version="1.1" creator="router" ' +
      'xmlns="http://www.topografix.com/GPX/1/1">',
    `  <metadata><name>${escape(name)}</name></metadata>`,
  ];
  for (const w of tripWaypoints(days)) {
    const desc = w.note ? `<desc>${escape(w.note)}</desc>` : '';
    lines.push(`  <wpt lat="${w.lat.toFixed(6)}" lon="${w.lon.toFixed(6)}">` +
               `<name>${escape(w.name)}</name>${stopComment(w)}${desc}` +
               '</wpt>');
  }
  for (const day of days) {
    lines.push(`  <trk><name>${escape(day.name)}</name><trkseg>`);
    for (const p of day.points) {
      const ele = p.length > 2 ? `<ele>${Math.round(p[2])}</ele>` : '';
      lines.push(`    <trkpt lat="${p[1].toFixed(6)}" ` +
                 `lon="${p[0].toFixed(6)}">${ele}</trkpt>`);
    }
    lines.push('  </trkseg></trk>');
  }
  lines.push('</gpx>');
  return lines.join('\n') + '\n';
}

/** One day of a parsed GPX: its points, and its waypoints without day. */
function day(parsed, n) {
  return {
    name: parsed.tracks[n - 1].name,
    points: parsed.tracks[n - 1].points,
    waypoints: parsed.waypoints.filter((w) => w.day === n)
      .map(({day: _, ...rest}) => rest),
  };
}

/** Douglas-Peucker on [lon, lat] points, tolerance in meters. */
function simplify(points, tolerance = 5) {
  if (points.length < 3) return points.slice();
  const ky = 110540;
  const kx = 111320 * Math.cos(points[0][1] * Math.PI / 180);
  const offset = (p, a, b) => {
    const ax = (a[0] - p[0]) * kx;
    const ay = (a[1] - p[1]) * ky;
    const dx = (b[0] - a[0]) * kx;
    const dy = (b[1] - a[1]) * ky;
    const length = dx * dx + dy * dy;
    const t = length ? Math.max(0, Math.min(1,
      -(ax * dx + ay * dy) / length)) : 0;
    return Math.hypot(ax + t * dx, ay + t * dy);
  };
  const keep = new Array(points.length).fill(false);
  keep[0] = keep[points.length - 1] = true;
  const stack = [[0, points.length - 1]];
  while (stack.length) {
    const [first, last] = stack.pop();
    let worst = 0;
    let index = -1;
    for (let i = first + 1; i < last; i++) {
      const d = offset(points[i], points[first], points[last]);
      if (d > worst) {
        worst = d;
        index = i;
      }
    }
    if (index >= 0 && worst > tolerance) {
      keep[index] = true;
      stack.push([first, index], [index, last]);
    }
  }
  return points.filter((_, i) => keep[i]);
}

function encode(points) {
  let out = '';
  let lastLat = 0;
  let lastLon = 0;
  for (const p of points) {
    const lat = Math.round(p[1] * 1e5);
    const lon = Math.round(p[0] * 1e5);
    for (let value of [lat - lastLat, lon - lastLon]) {
      value = value < 0 ? ~(value << 1) : value << 1;
      while (value >= 0x20) {
        out += String.fromCharCode((0x20 | (value & 0x1f)) + 63);
        value >>= 5;
      }
      out += String.fromCharCode(value + 63);
    }
    lastLat = lat;
    lastLon = lon;
  }
  return out;
}

function decode(text) {
  const points = [];
  let index = 0;
  let lat = 0;
  let lon = 0;
  while (index < text.length) {
    const deltas = [];
    for (let k = 0; k < 2; k++) {
      let result = 0;
      let shift = 0;
      let byte;
      do {
        byte = text.charCodeAt(index++) - 63;
        result |= (byte & 0x1f) << shift;
        shift += 5;
      } while (byte >= 0x20);
      deltas.push(result & 1 ? ~(result >> 1) : result >> 1);
    }
    lat += deltas[0];
    lon += deltas[1];
    points.push([lon / 1e5, lat / 1e5]);
  }
  return points;
}

module.exports = {parse, day, build, tripWaypoints, assignDays, simplify,
                  encode, decode};
