// Uploads a route or trip as one GPX file (a track per day),
// or replaces the file with the same title, in whatever folder it is.
// Expects: const JOB = {title, tracks: [{name, polyline}], waypoints};
// (the dmd part of save_route's result), after common.js.

await (async () => {
  const tracks = JOB.tracks.map((t) => ({name: t.name,
                                         points: dmdDecode(t.polyline)}));
  const file = new File([dmdGpx(JOB.title, tracks, JOB.waypoints)],
                        `${JOB.title}.gpx`, {type: 'application/gpx+xml'});
  const same = ((await dmdList()).files || [])
    .filter((f) => f.title === JOB.title);
  if (same.length > 1) {
    throw new Error(`${same.length} files are called "${JOB.title}" in ` +
                    'DMD HUB: ask the rider which one to replace');
  }
  let result;
  if (same.length) {
    await dmdEdit(same[0]._id, JOB.title, file, same[0].country);
    result = {action: 'replaced', id: same[0]._id};
  } else {
    const start = tracks[0].points[0];
    const reverse = await (await fetch(
      '/core/helpers/locations/nominatim_proxy.php', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({action: 'reverse', lat: start[1],
                              lon: start[0], zoom: 5}),
      })).json();
    const country = (reverse.address || {}).country || '';
    const data = new FormData();
    data.append('ajax_action', 'bulk_upload_gpx');
    data.append('gpx_file', file);
    data.append('continent', 'Europe');
    data.append('country', country);
    for (const key of ['region', 'gpx_meta_description', 'gpx_meta_author',
                       'gpx_meta_link', 'gpx_meta_keywords']) {
      data.append(key, '');
    }
    const uploaded = await (await fetch('/account/profile/gpx/', {
      method: 'POST', body: data})).json();
    if (!uploaded.success) {
      return JSON.stringify({title: JOB.title, action: 'failed',
                             error: uploaded.error});
    }
    // DMD title-cases the name on upload: set it back exactly
    if (uploaded.title !== JOB.title) {
      await dmdEdit(uploaded.gpx_id, JOB.title, null, country);
    }
    result = {action: 'uploaded', id: uploaded.gpx_id};
  }
  const check = ((await dmdList()).files || [])
    .find((f) => f._id === result.id);
  return JSON.stringify({title: JOB.title, ...result,
                         title_ok: Boolean(check && check.title === JOB.title),
                         km: check && check.gpx_length_km,
                         tracks: tracks.length});
})();
