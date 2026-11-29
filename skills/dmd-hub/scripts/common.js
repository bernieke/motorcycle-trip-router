// Helpers for the DMD HUB GPX files page (hub.dmdnavigation.com),
// run in the page with the rider's session.
// Prepend this file to upload.js, download.js or list.js.

async function dmdList() {
  const response = await fetch('/api/gpx-manager.php?action=list&recursive=1');
  return response.json();
}

function dmdDecode(text) {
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

function dmdEncode(points) {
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

function dmdEscape(text) {
  return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

/** Stop details (place_id, stop_minutes) and the day (track number)
 *  of a multi-day trip travel in a waypoint's <cmt>. */
function dmdStopComment(w) {
  const parts = ['place_id', 'stop_minutes', 'day']
    .filter((k) => w[k]).map((k) => `${k}=${w[k]}`);
  return parts.length ? `<cmt>${dmdEscape(parts.join(';'))}</cmt>` : '';
}

/** GPX with the waypoints and one track per day:
 *  tracks [{name, points: [[lon, lat], ...]}]. */
function dmdGpx(title, tracks, waypoints) {
  const wpts = (waypoints || []).map((w) =>
    `<wpt lat="${w.lat}" lon="${w.lon}"><name>${dmdEscape(w.name)}</name>` +
    dmdStopComment(w) +
    (w.note ? `<desc>${dmdEscape(w.note)}</desc>` : '') + '</wpt>');
  const trks = tracks.map((t) =>
    `<trk><name>${dmdEscape(t.name)}</name><trkseg>\n` +
    t.points.map((p) =>
      `<trkpt lat="${p[1].toFixed(5)}" lon="${p[0].toFixed(5)}"/>`)
      .join('\n') + '\n</trkseg></trk>');
  return '<?xml version="1.0" encoding="UTF-8"?>\n' +
    '<gpx version="1.1" creator="router" ' +
    'xmlns="http://www.topografix.com/GPX/1/1">\n' +
    `<metadata><name>${dmdEscape(title)}</name></metadata>\n` +
    wpts.join('\n') + '\n' + trks.join('\n') + '\n</gpx>\n';
}

/** Saves the edit form of a file with a new title and,
 *  optionally, a replacement GPX file.
 *  The form's country list is filled by the page's own scripts,
 *  so a parsed copy has none: pass the country to keep it. */
async function dmdEdit(id, title, file, country) {
  const html = await (await fetch(
    `/account/profile/gpx/edit/?id=${encodeURIComponent(id)}`)).text();
  const page = new DOMParser().parseFromString(html, 'text/html');
  const form = [...page.forms].find((f) => f.elements['submit_edit_gpx']);
  if (!form) throw new Error(`no edit form for ${id} (logged out?)`);
  const data = new FormData(form);
  data.set('title', title);
  if (!data.get('continent')) data.set('continent', 'Europe');
  if (!data.get('country') && country) data.set('country', country);
  if (file) data.set('gpx_file', file);
  const response = await fetch(form.getAttribute('action'),
                               {method: 'POST', body: data});
  if (!response.ok) throw new Error(`saving ${title}: ${response.status}`);
}
