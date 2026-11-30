# motorcycle-trip-router

Plans, checks, and saves motorcycle rides with Claude: scenic, curvy roads, few stops, no motorways, out of rush-hour traffic, and out of the dark and the low sun. Multi-day trips get overnight stops with accommodation and dinner checked. The result is one GPX file per trip (a track per day), optionally mirrored to DMD HUB for DMD2.

## Architecture

```
Claude Desktop (chat) or Claude Code
 ├─ skills/   plugin with the skills plan-route, check-route, and dmd-hub:
 │            what the rider wants, and the planning procedure
 └─ mcp/      MCP server "router" (Node.js, stdio)
              tools; keeps planned routes in memory, writes GPX files to GPX_DIR
                │ HTTP (ROUTER_URL)
                ▼
    router/   router API (Python, Flask, Docker)
              ├─ GraphHopper 11.1 servers, one per graph in use (Java)
              ├─ graphs built on demand from OpenStreetMap extracts,
              │  with a Java import extension for junctions, bends, and scenery
              └─ external data and APIs (below)
```

- **`skills/`**: the `router` plugin (`skills/.claude-plugin/plugin.json`), with the skills that tell Claude how to plan (the rider's priorities, soft and hard via points, judging and improving a route, lunch stops, accommodation, traffic, saving, and DMD HUB). This repo is its marketplace (`.claude-plugin/marketplace.json`).
- **`mcp/`**: the `router` MCP server (JSON-RPC over stdio, Node.js 18 or newer, no dependencies). It forwards planning to the router API and keeps the routes, so GPX files never pass through the conversation. It asks the rider to confirm the trip's name once, at the start (`name_trip`), and writes `<name>.gpx` to `GPX_DIR`.
- **`router/`**: the router API.
  - **Graphs**: a trip uses the smallest graph covering it; otherwise one is built under the trip's name from Geofabrik extracts (5–15 minutes from downloaded extracts). Sea and islands without a route point are left out. When a planned route comes within 10 km of land outside the graph, the neighbouring regions are added. Extracts and graphs are refreshed after 30 days.
  - **Routing**: every plan sends GraphHopper a custom model built from the rider's preferences (`code/plan.py`): speed limits, road classes, towns, rush hours, curves, scenery, relief, and penalties for traffic signals, busy crossings, yields, and turns.
  - **Analysis** (`code/analyze.py`): km per speed limit and road class, junction stops, side quests, sun (darkness, sun in the eyes), arrival times, and a trace every 10 km. Soft via points only shape the route: they move onto the best nearby road.
  - **GraphHopper servers**: started on demand, one per graph, side by side as long as memory allows, and stopped after an hour unused.
  - **Graphs page**: the service's root URL lists the graphs (regions, size, last use, a map of their regions), deletes them, and shows the downloaded extracts.

## External data and APIs

| Source | Used for | Key |
|---|---|---|
| Geofabrik | OpenStreetMap extracts to build graphs from | none |
| Natural Earth (10 m land) | leaving sea and islands without a route point out of graphs | none |
| ESA WorldCover, Copernicus DEM | scenery values per road: forest, water, open land, relief, ridges | none |
| SRTM (through GraphHopper) | elevation, ascent and descent | none |
| Nominatim (OpenStreetMap) | geocoding place names | none |
| Google Routes API | the traffic check: expected delays at the planned times (live for "now"), and where Google won't follow the route (closures, one-ways, turn restrictions); about one request per 25 km | `GOOGLE_API_KEY` |
| Google Places API | `find_places`: restaurants, hotels, and other stops along a stretch, with ratings and opening hours at the time you get there; rechecking stops in `check_route` | `GOOGLE_API_KEY` |
| TomTom Traffic Incidents | roadworks, closures, and traffic jams in `check_route` | `TOMTOM_API_KEY` |
| GIPOD, Trafiroutes | roadworks and closures in Flanders and Wallonia | none |
| Google Maps website (Claude in Chrome) | checking riding times | none |
| DMD HUB (Claude in Chrome) | mirroring saved trips to DMD2, with `DMD_HUB_INTEGRATION` | the rider's login |

Both keys are optional. Without `GOOGLE_API_KEY` the service skips the traffic check and the stop rechecks, and `find_places` is unavailable: the skills then propose towns for lunch and the night, and the rider picks the places. Without `TOMTOM_API_KEY`, roadworks come only from GIPOD and Trafiroutes. Google requests are capped at the free monthly allowances (Routes 5000, Places 1000 per SKU), counted in `<data>/quota`. `router_status` shows which features a service has.

## Restricted roads

Motorways (with `AVOID_MOTORWAYS`), roads with a speed limit above `MAX_SPEED`, and trunk roads (expressways, national highways) are restricted: a route only rides them inside `allow` areas, which Claude adds only after the rider agrees. When a route over trunk roads or roads above `MAX_SPEED` is much faster (at least 10 minutes and 10% of the riding time), the plan's summary offers it as `restricted_shortcut`. When there's no route at all without restricted roads, motorways included, the plan's status is `restricted`. Both list the stretches, with the allow areas that would permit them. A skill can also change the limits for a whole ride (`prefs` `motorway`, `max_speed`, and `prefer_max_speed`) when the rider asks.

## Rules specific to Belgium

- **Speed limits**: roads without a maxspeed tag get the legal default of their region (90 km/h outside built-up areas in Wallonia, 70 in Flanders and Brussels, 50 or 30 inside).
- **Walloon forests**: the Walloon Forest Code only allows motor vehicles on paved roads in forests. With off-road riding allowed or preferred, the service still blocks unpaved roads in Walloon forests. Elsewhere it follows OpenStreetMap access tags.
- **Roadworks**: GIPOD and Trafiroutes only cover Belgium.

## Running the service

Needs Docker, about 4 GB of memory free plus up to 3–4 GB per graph in use (a graph's server gets 1 GB plus twice its size), and disk for extracts, graphs, and rasters (10 GB or more depending on the areas).

1. Copy `router/config.env.example` to `router/config.env` and fill it in.
2. Add the service to a `docker-compose.yaml` in the checkout:
   ```yaml
   router:
     build: ./router
     restart: unless-stopped
     env_file: router/config.env
     environment:
       - TZ=Europe/Brussels
     volumes:
       - ./router/code:/code
       - /path/to/router-data:/data
     ports:
       - 127.0.0.1:8000:8000
   ```
   The code is mounted, so code changes need only a restart of the container; the Dockerfile builds the GraphHopper extension.
3. `docker compose build router && docker compose up -d router`. Put it behind a reverse proxy for HTTPS if Claude runs on another machine; the API has no authentication, so keep it on your own network or VPN.
4. Optionally build graphs in advance, from the graphs page or with `curl -X POST <url>/build -H 'Content-Type: application/json' -d '{"name": "Belgium", "regions": ["belgium"]}'` (Geofabrik region ids). `curl <url>/status` shows builds and running graphs, and `curl -X DELETE <url>/graphs/Belgium` deletes one.

| Setting (`config.env`) | Default | |
|---|---|---|
| `GOOGLE_API_KEY` | none | Google Cloud project with the Routes API and the Places API (New) |
| `TOMTOM_API_KEY` | none | TomTom developer key (Traffic API) |
| `AVOID_MOTORWAYS` | `true` | `false` lets routes use motorways like any other road |
| `MAX_SPEED` | `90` | roads with a higher speed limit are restricted |
| `PREFER_MAX_SPEED` | `70` | roads with a higher speed limit (up to `MAX_SPEED`) are mildly avoided |

## MCP server settings

Environment variables of the `router` MCP server, set in Claude Desktop's or Claude Code's config below:

| Setting | |
|---|---|
| `ROUTER_URL` | the router service |
| `GPX_DIR` | the folder GPX files are saved in and loaded from |
| `DMD_HUB_INTEGRATION` | `true` mirrors saved trips to DMD HUB and reads back the rider's changes there (needs Claude in Chrome); off by default |
| `DMD_HUB_ACCOUNT` | the account Claude picks when it signs in to DMD HUB (for example the Google account); without it, Claude asks |

## Claude Desktop

Clone this repo.

1. **Skills**: in the left sidebar, **Plugins > Add > Add marketplace**, enter the GitHub repo (`<owner>/motorcycle-trip-router`; for a private repo the dialog asks to connect GitHub and to give the Claude GitHub App access to it), then add the skills: on the **Plugins** page, search for `router`, open "Router" (Skills · By you), and click **Add**. The Router page then lists the skills check-route, dmd-hub, and plan-route.
2. **Tools**: with Claude Desktop closed, add to `mcpServers` in `claude_desktop_config.json` (`~/.config/Claude/` on Linux):
   ```json
   "router": {
     "command": "node",
     "args": ["/path/to/motorcycle-trip-router/mcp/index.js"],
     "env": {
       "ROUTER_URL": "https://router.example.com",
       "GPX_DIR": "/path/to/routes",
       "DMD_HUB_INTEGRATION": "true",
       "DMD_HUB_ACCOUNT": "you@example.com"
     }
   }
   ```
   It shows in Settings > Plugins as "router · Local dev · Local MCP server" (logs: `~/.config/Claude/logs/mcp-server-router.log`).

Updates: skills come from the marketplace: after a push, **Plugins > Add > Manage marketplaces**, the marketplace's "…" menu, **Check for updates** (it shows the synced commit). Tools need a `git pull` and a restart of Claude Desktop.

## Claude Code

Sessions started in the checkout get the tools from `.mcp.json` (the first session asks to approve the `router` server) and the skills from the plugin, enabled in `.claude/settings.local.json` (not committed: it holds your own paths):

```json
{
  "env": {
    "ROUTER_URL": "https://router.example.com",
    "GPX_DIR": "/path/to/routes",
    "DMD_HUB_INTEGRATION": "true",
    "DMD_HUB_ACCOUNT": "you@example.com"
  },
  "extraKnownMarketplaces": {
    "motorcycle-trip-router": {
      "source": {"source": "directory", "path": "/path/to/motorcycle-trip-router"}
    }
  },
  "enabledPlugins": {
    "router@motorcycle-trip-router": true
  }
}
```

The skills run as `/router:plan-route`, `/router:check-route`, and `/router:dmd-hub`; edits take effect in the next session.

If you use the same Claude account for Claude Desktop, the plugin added there also syncs to Claude Code, as `router@synced`, into every session: outside the checkout its skills would have no tools, and inside it they'd come twice. `"enabledPlugins": {"router@synced": false}` in `~/.claude/settings.json` turns off just that copy.
