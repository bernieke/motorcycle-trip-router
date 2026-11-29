// Reads a GPX file from DMD HUB with its tracks as compact polylines,
// for load_route.
// Expects: const JOB = {title, folder: name, only needed when several
// files have that title}; after common.js.

await (async () => {
  const list = await dmdList();
  const folders = new Map((list.folders || []).map((f) => [f.id, f.name]));
  const matches = (list.files || []).filter(
    (f) => f.title === JOB.title &&
           (!JOB.folder || folders.get(f.folder_id) === JOB.folder));
  if (!matches.length) throw new Error(`no file "${JOB.title}" in DMD HUB`);
  if (matches.length > 1) {
    throw new Error(`"${JOB.title}" is in several folders: ` +
                    matches.map((f) => folders.get(f.folder_id) || '(top)')
                      .join(', ') + '; pass the folder');
  }
  const file = matches[0];
  const text = await (await fetch(file.file_path)).text();
  const doc = new DOMParser().parseFromString(text, 'application/xml');
  const coordinates = (el) => [parseFloat(el.getAttribute('lon')),
                               parseFloat(el.getAttribute('lat'))];
  const nameOf = (el) => {
    const name = [...el.children].find((c) => c.tagName === 'name');
    return name ? name.textContent : '';
  };
  let tracks = [...doc.getElementsByTagName('trk')].map((t) => ({
    name: nameOf(t),
    points: [...t.getElementsByTagName('trkpt')].map(coordinates)}));
  if (!tracks.some((t) => t.points.length)) {
    tracks = [...doc.getElementsByTagName('rte')].map((r) => ({
      name: nameOf(r),
      points: [...r.getElementsByTagName('rtept')].map(coordinates)}));
  }
  const waypoints = [...doc.getElementsByTagName('wpt')].map((w) => {
    const [lon, lat] = coordinates(w);
    const desc = w.getElementsByTagName('desc')[0];
    const cmt = w.getElementsByTagName('cmt')[0];
    const stop = {};
    for (const part of (cmt ? cmt.textContent : '').split(';')) {
      const [key, value] = part.split('=').map((s) => (s || '').trim());
      if (key === 'place_id' && value) stop.place_id = value;
      if (key === 'stop_minutes' && value) stop.stop_minutes = Number(value);
      if (key === 'day' && value) stop.day = Number(value);
    }
    return {lat, lon, name: nameOf(w),
            ...(desc ? {note: desc.textContent} : {}), ...stop};
  });
  return JSON.stringify({
    name: JOB.title,
    folder: folders.get(file.folder_id) || null,
    km: file.gpx_length_km,
    modified: file._modified,
    tracks: tracks.filter((t) => t.points.length)
      .map((t) => ({name: t.name, polyline: dmdEncode(t.points)})),
    waypoints,
  });
})();
