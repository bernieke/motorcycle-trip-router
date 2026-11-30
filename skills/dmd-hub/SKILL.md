---
name: dmd-hub
description: Mirror motorcycle routes to the rider's DMD HUB GPX files (hub.dmdnavigation.com) and read back routes the rider changed there. Use after saving a route with save_route, or when the rider edited a route in DMD HUB or its planner.
---

# DMD HUB GPX files

Only for riders with the DMD HUB integration on (`router_status` `dmd_hub_integration`, set with `DMD_HUB_INTEGRATION=true` for the `router` MCP server): otherwise `save_route` has no `dmd` part, and nothing goes to DMD HUB.

DMD HUB has no API for third parties: everything goes through the rider's logged-in browser session, with the Claude in Chrome tools.

## The page

Work in a tab of your own on `https://hub.dmdnavigation.com/account/profile/gpx/`. If it's logged out (a redirect to the login page, or 401 "Authentication required" from a script), sign in yourself with the login method the rider uses there, such as Sign in with Google, and pick the rider's account in the account chooser: `router_status` `dmd_hub_account`, or else ask the rider which one. When it asks for a password, a 2FA code, or a new consent, stop and ask the rider to finish it; never fill in credentials. Run scripts with `javascript_tool`; don't click through the UI. Its delete and other buttons open confirmation dialogs that block the browser tools.

## Scripts

Read the scripts from this skill's `scripts/` folder. Each call is one `javascript_tool` run with:
1. `const JOB = <json>;` when the script expects a JOB,
2. the contents of `scripts/common.js`,
3. the contents of the script itself.

A JOB too large to paste (a multi-day trip, or a save result the client stored in a file): write it to a JSON file, add a file input to the page with `javascript_tool` (`id` `claude-job-input`), give it the file with `file_upload`, and start the run with `const JOB = JSON.parse(await document.getElementById('claude-job-input').files[0].text());` instead.

The script's result is its last expression (a JSON string).

- `scripts/upload.js`: JOB is the `dmd` part of `save_route`'s result, unchanged: `{title, tracks: [{name, polyline}], waypoints}`, one file with a track per day. It replaces the file with the same title wherever the rider keeps it in DMD HUB, keeping DMD's id so links and the DMD2 app stay in sync, or uploads a new file at the top level. It returns `uploaded` or `replaced`, `title_ok`, `km` and `tracks`. Report anything that is not ok.
- `scripts/download.js`: JOB is `{title}`, plus `folder` when several files have that title. Returns `{name, folder, km, modified, tracks: [{name, polyline}], waypoints}`; pass `name`, `tracks` and `waypoints` to `load_route` to check, re-plan around, or save the rider's version.
- `scripts/list.js`: no JOB. Lists files with their folder, length and last change, to find what the rider edited.

## Rules

- Upload only what `save_route` saved, under the same name: the GPX folder and DMD HUB mirror each other.
- Replacing a file in DMD HUB overwrites the rider's version there. When the rider may have edited it since the last upload (compare `modified` from `list.js`), download it first and ask before replacing.
- Changes the rider made in DMD HUB come back through `download.js`, then `load_route` and `save_route` under the GPX file's name, with its subfolder when it has one (after `name_trip` with that name, unless that GPX file was already loaded with `load_route`), so the GPX folder stays current.
- The DMD copy is the track simplified to within about 5 m, without elevation; the GPX folder keeps the full file.
- A multi-day trip is one file with a track per day: in DMD2's GPX manager the rider shows only the day being ridden (Tracks, eye icon).
