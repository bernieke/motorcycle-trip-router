---
name: plan-route
description: Plan a scenic motorcycle ride (one day or a multi-day trip), save it as GPX in the rider's routes folder and mirror it to DMD HUB. Use for /plan-route or any request to plan a motorcycle ride, from a start point with an optional destination, riding duration, date or time of day, lunch stop or off-road wish.
---

# Plan a motorcycle route

Tools of the `router` server: `name_trip`, `plan_route`, `find_places`, `save_route`, `load_route`, `check_route`, `geocode`, `router_status`. Routes stay on the router service and in the `router` server; GPX files never pass through the conversation.

## Input

`/plan-route <info>`: free text containing at least the start. Extract:
- **from** (required)
- **to**: absent means a round trip back to the start, unless the text says otherwise
- **duration**: riding time, excluding stops
- **when**: date, time of year and/or time of day. Without a date, assume the next Saturday at 10:00 and say so. For a time of year without a date, pick a representative Saturday in it.
- **days**: a multi-day trip, with or without overnight places
- **lunch** (or other stops): "have lunch at a nice restaurant", "coffee stop"
- **offroad**: "allow offroad" → `allow`, "prefer offroad" → `prefer`; otherwise `avoid`
- any wishes about areas, roads or stops

Ask only when the start is missing or ambiguous, and have the rider confirm the trip's name first (step 0).

## What the rider wants

In order of importance:
1. Never motorways. The service restricts them, along with roads above its speed limit and trunk roads (expressways, national highways): it only rides them when the rider allowed it (see "Restricted roads").
2. Not stuck in traffic: avoid roads that are busy at the times they are ridden.
3. Few stops: avoid traffic signals, crossing busy roads without signals, and junctions where you have to stop and look (yield, priority to the right). Roundabouts count as a minor stop.
4. Scenic, hilly, curvy roads, preferably smooth sweeping curves rather than a series of 90 degree corners.
5. Roads with a 70 km/h limit, then 90 km/h; little time on 50 km/h roads through towns.
6. No side quests: turning off a road only to rejoin it shortly after. That is a shortcut in distance but rarely in time, and it costs two turns out of and into traffic. Detours that go somewhere nicer are fine; the route may roam far from the direct line.
7. No riding in the dark, and avoid riding into a low sun (sunrise or sunset).

## Procedure

0. **Name the trip**, before anything else. Call `router_status` (its `features` say whether `find_places` and traffic checks are available, `limits` gives the speed limits, and `dmd_hub_integration` whether routes are mirrored to DMD HUB). Propose a name in the style of the existing routes (e.g. "2027-05 Ardennen", or "2027-02 Kerala/day 1" for a file in a subfolder of the routes folder) and call `name_trip` with it: the rider confirms or changes it once, in a prompt from the `router` server. If the result says the client cannot ask, ask in the chat and call `name_trip` again with `name_confirmed: true`. Use the confirmed name as `trip` for every `plan_route` and as the name for `save_route`; never ask for it again. A saved trip loaded with `load_route` from the routes folder (`name_confirmed` in its result) keeps its name without asking.
1. **Resolve places.** Pass names as `{"query": ...}` points, or use `geocode` first when a name is ambiguous.
2. **Design the ride.** Use your own knowledge of good motorcycle areas (for Belgium e.g. the valleys of the Ourthe, Amblève, Lesse, Semois and Salm, the Hautes Fagnes, the Eifel, the Luxembourg Oesling, the French Ardennes) to pick via points so the route visits them in a sensible order without backtracking. Use as few as the shape of the ride needs: the router finds the roads between them.
   - **Soft and hard via points**: a via point you pick yourself only shapes the route: give it `soft: true`. The service then lets the route pass within `radius_km` (default 2) of it rather than through it, so the route takes the best roads in that area instead of riding into a village centre. Hard via points (no `soft`) are routed through exactly: every point with a `name` (stops, accommodation, places to visit), addresses, and places the rider explicitly wants to ride through. A town the rider mentions without saying they want to ride through it is soft; when it's unclear, ask: riding through a town can be nice, and that's the rider's call.
   - Tell the rider which via points you added yourself, and whether each is soft or hard.
   - **Waypoints in the GPX**: the start, the end, stops (`place_id` or `stop_minutes`) and points with a `name` become waypoints. Via points that only shape the route get no `name`, so they stay out of the GPX.
   - **Places the rider asks for** (a viewpoint, a sight, a fuel station, a shop, anything): what the rider asked decides how each one goes in. A place the route has to reach is a hard via point with a `name`. A place the rider only wants in the GPX, without the route changing for it, goes in `marks`: `summary.marks` gives the km where the route passes closest and how far off it is. When it's unclear which the rider wants, ask.
   - Round trip: start with `round_trip.distance_km` ≈ duration × 45 km/h. The result length is approximate: compare `riding_time` with the requested duration and adjust. Try a few `seed` values and/or `heading` to compare loops, or build the loop from via points instead when the area matters.
   - A to B with a duration longer than the direct ride: add via points through scenic areas to fill the time.
   - A destination in a town is fine: town penalties don't apply within 3 km of the route's hard points (not around soft ones).
3. **Call `plan_route`** with `name`, `trip` (the confirmed name, the same for every day of a trip) and `depart`. If the status is `building`, no prepared map covers this area yet and one is being built under the trip's name: tell the rider (from already downloaded regions this takes about 5–15 minutes, new regions add their download), check `router_status` now and then, and retry.
4. **Judge the summary:**
   - `km_by_speed_limit`: `>90` should be 0, most km in `51-70` and `71-90`, little `<=50`.
   - `junctions`: `signals`, `busy_crossings` and `busy_yields` list locations; `yields`, `turns` and `hairpins` are counts.
   - `sidequests`: each entry leaves `road` and rejoins it (`off_road_km` ridden elsewhere, `beeline_km` between the two points). Treat it as a problem unless the part in between is clearly the nicer road.
   - `smooth_curves_0_15` and `scenic_0_15`: higher is better; compare variants.
   - `sun`: `dark` and `sun_in_eyes` ranges with km and times, plus sunrise and sunset.
   - `points`: arrival (and leave) time at every point.
   - `moved_via_points`: soft via points the service moved, with how far: onto the route it takes without them when that passes within their radius, or else, when the route rode in and back out to reach them, to where that out-and-back starts. A soft point the route only passes far away from shapes the route and stays.
   - `rush_hour_rules`: whether rush-hour avoidance was active.
   - `trace`: a point every 10 km with the road, to see where the route goes.
   - `restricted_shortcut`: see "Restricted roads" below.
5. **Restricted roads.** The service only rides motorways, roads above `max_speed` (default in `router_status` `limits`), and trunk roads inside `allow` areas. Sometimes such a road is the only sensible way: a river bridge, a pass, the only road through.
   - Status `restricted`: there is no route at all without them, motorways included. `restricted_shortcut` in the summary: a route over trunk roads or roads above `max_speed` is much faster (`saves_minutes`, `saves_km`); motorways are never offered as a shortcut.
   - The router only offers what it would pick itself. When Google Maps or the rider's own knowledge shows a clearly shorter way along a restricted road (a coast road, a bridge), add a soft via point on that way: if the router then needs the restricted road to get there, it offers it.
   - Both list the `stretches`: roads, `why` (motorway, its speed limit, or trunk road), km, and where. Ask the rider whether to allow them, naming each stretch with its roads, length, and what it saves. Weaving through side streets next to a trunk road, or a long detour around a river, is usually worse than a short stretch of that road.
   - Only with the rider's permission, add the `allow` areas of the stretches they accept to `allow` and plan again. Never allow a stretch the rider didn't accept, and mention allowed stretches in the report.
   - For a whole ride on other terms (the rider wants a motorway transfer, or a country where the main roads have higher speed limits), override `motorway` (1 allows), `max_speed` or `prefer_max_speed` in `prefs`, again only when the rider asked for it.
6. **Improve**, typically 2 to 5 iterations:
   - A busy crossing, a cluster of signals, a signal in a busy town, or a side quest: add an `avoid` bbox of about 300 m around its `at` coordinate, or move a via point. A single traffic light elsewhere is already penalized by the router: leave it. Keep an avoid box only when the route is better overall than the plan without it: compare turns, yields, km at 50 km/h, and curves, not only the signal count.
   - Too many towns: lower `fifty`, `city` and `residential`. Too few curves: raise `sweep` (default 0.12, max 0.2). Not scenic enough: raise `scenic` (default 0.12, max 0.2) and `hills` (default 0.06, max 0.1). Stronger values make routes longer.
   - Sun in the eyes: reverse the loop (round trip: change `heading` by 180; via points: reverse their order) or shift the departure. Darkness: start earlier or shorten the ride. Propose this to the rider rather than silently changing their time.
7. **Lunch or other stops** (only when asked):
   - Plan the ride first, then pick the stretch where you'd be around lunchtime (from `trace` / `points`, typically arriving between 12:00 and 13:30).
   - Without `features.places`, `find_places` isn't available: suggest towns on that stretch for the rider to pick a restaurant in, and add the one they choose as below.
   - `find_places` on that km range (`query` e.g. "restaurant", `stop_minutes` 60–75). Prefer good ratings with enough reviews, little `off_route_m`, `open_on_arrival` and `open_long_enough` true, `status` OPERATIONAL, and a place that suits a motorcycle stop (parking, terrace in summer).
   - Opening hours from Google only include holidays and exceptions for the coming week. For rides further ahead, check the place's website and socials for annual closing (vacation, "congés", "Betriebsurlaub") around the ride date.
   - Add the restaurant as a via point with `name` (the restaurant), `place_id` (from `find_places`), `note` (opening hours that day, phone, website) and `stop_minutes`, then plan again: times after the stop shift accordingly. The place id and stop time are kept in the GPX, so `/check-route` can recheck the restaurant later.
   - A stop you picked yourself (not one the rider asked for) has to earn its place: plan the ride once more with a soft point at the same spot instead. When that route is clearly better (scenic and curve scores, busy crossings, km in towns, riding time), pick another place along the better route with `find_places`. If every option forces a clearly worse route (a big detour, busy roads, lunch at an odd hour, riding into the dark), say so and suggest packing a lunch instead. Tell the rider which stops you replaced and why.
8. **Off-road** (only when asked): `offroad` `allow` or `prefer`. Motor vehicles may only use paved roads in Walloon forests, so the service blocks unpaved roads in Walloon forest. Elsewhere it follows OSM access tags: mention that local rules can still forbid a track.
9. **Multi-day trips**:
   - **Where each day ends**: from the riding time per day, pick a place worth spending the evening: a town or attractive village (old centre, river, view) with restaurants and a bar within walking distance, since nobody rides after dinner. Never an isolated hotel in the middle of nowhere. Prefer a place on the way of the next day rather than a detour.
   - Plan every day as its own route (overnight places as start and end, each day with its own `depart`), each judged as above, arriving well before sunset.
   - **Accommodation**, for every night: `find_places` on the last km of the day ending there, with `query` "hotel" and `included_type` `lodging`, and again with local terms ("chambres d'hôtes", "B&B", "Gasthof", "Pension"). Prefer places in the centre or within walking distance of it (address, `off_route_m`), with good ratings and enough reviews, `status` OPERATIONAL, and closed or private parking or a garage for the motorcycles (website and reviews; say when it's unknown). Check the website for seasonal closing on that date.
   - Without `features.places`, skip the accommodation and dinner searches: propose the overnight towns, and the rider looks for a place to stay there.
   - **Dinner**: check that restaurants within walking distance are open that evening (`find_places` "restaurant" on the same stretch; read their hours for the evening rather than `open_on_arrival`, which is the arrival time). Many close on Sunday to Tuesday evenings, and in small villages out of season.
   - Test each accommodation before proposing it, like a self-picked stop (step 7), on the day that ends there and the day that starts there.
   - Propose 2 or 3 accommodations per night: name, where it is relative to the centre, rating, price level, parking, website, and phone. The rider chooses and books; never book or fill in booking forms.
   - The chosen accommodation becomes the end of that day and the start of the next, with `name`, `place_id`, and a `note` (address, phone, website, check-in time); re-plan both days.
10. **Traffic and Google check.** When the route is good, plan once more with `traffic: true` (only with `features.traffic`; otherwise skip to the riding times). The Google quota is 5000 requests a month, about one per 25 km per check, so only use `traffic: true` on candidates you would ship.
   - For each entry in `traffic.slow_sections` add its `avoid_bbox` to `avoid` and re-plan.
   - The router follows OpenStreetMap's one-way streets and turn restrictions itself: don't check its routes for them separately (for example against Overpass); `traffic.deviations` covers what OpenStreetMap gets wrong. Routes from elsewhere (another router, the rider's DMD HUB edits) only get that Google check.
   - Treat every entry in `traffic.deviations` as a problem: Google doesn't know that road (a forest track, a missing link) or won't take it that way (a closure, a one-way, a turn restriction). Re-plan around it with an `avoid` bbox or other via points until none is left, unless Google only prefers a parallel road (`google_km` within about 20% of `ours_km`, and the same road is accepted in the other direction).
   - **Riding times**: check every day against Google Maps directions in Claude in Chrome (`https://www.google.com/maps/dir/?api=1&origin=…&destination=…&waypoints=…&travelmode=driving`, with about 8 points from `trace` as waypoints). Its distance must be within about 3% of the route's; otherwise it took other roads, so pick other trace points. Use Google's time instead of `riding_time` for the arrival times, lunch timing and the report. Scale the times of stops along the way by the same factor.
11. **Save.** Call `save_route` with the confirmed name and the route_ids in day order: it doesn't ask again. Keep a list of each day's latest route_id while planning, and check the `days` of the result (where each day starts and ends) against the plan; if a day is wrong, save again with the right route_ids. The result is one file `<name>.gpx`: a multi-day trip has a track `<name> (day N)` per day, with each waypoint's day kept in its comment, and the overnight stop only once (as the end of its day). To change one day of a saved trip later, `load_route` the file (a route_id per day), re-plan that day with its marks, and save all days' route_ids in order.
12. **Mirror to DMD HUB** (only with `dmd_hub_integration`) with the `dmd-hub` skill (upload with the `dmd` part of the save result), so the rider can look at it straight away.
13. **Report** briefly: the file, distance, riding time (Google's), start and finish time, stops with their times, the accommodation options per night, sunset, the areas and notable roads it passes, the via points you added (soft or hard), every avoid area and every allowed restricted stretch, each with its reason, the remaining compromises (signals, busy crossings, dark or low sun, expected delays), and which tradeoffs you made.

## Back and forth

- With `dmd_hub_integration`, the rider's own changes in DMD HUB: read them back with `dmd-hub` (`download.js` → `load_route`), then check, re-plan around them, or save them to the GPX folder under the same name.
- Changes you propose (re-plan with avoid areas or via points, another lunch stop): explain them first; once the rider agrees, re-plan, save under the same name and, with `dmd_hub_integration`, replace the file in DMD HUB.
- Avoid areas belong to the plan that needed them, for example a road closed on one day. When re-planning later (another day, a newer router, the rider's changes), start without them and add each one again only if the new summary still shows its problem.
- Suggest running `/check-route` close to the ride date and on the morning of the ride.

## DMD2

DMD HUB keeps the route as a track: it is imported exactly. DMD2's "Convert to Route" rebuilds it from at most 50 waypoints with its own "Match any road" profile, which can deviate: check the converted route on the map.
