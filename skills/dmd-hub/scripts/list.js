// Lists the rider's DMD HUB folders and GPX files.
// Expects nothing, after common.js.

await (async () => {
  const list = await dmdList();
  const folders = new Map((list.folders || []).map((f) => [f.id, f.name]));
  return JSON.stringify((list.files || []).map((f) => ({
    title: f.title,
    folder: folders.get(f.folder_id) || null,
    km: f.gpx_length_km,
    modified: f._modified,
  })));
})();
