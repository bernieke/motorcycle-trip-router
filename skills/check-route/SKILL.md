---
name: check-route
description: Check a motorcycle route (planned with plan-route, saved in the routes folder, or edited in DMD HUB) for roadworks, closures, expected traffic, sun, and whether its restaurants and other stops are open, on the ride date or right now, and fix what needs fixing. Use for /check-route or when the rider asks whether a planned route is still OK.
---

# Check a motorcycle route

Tools of the `router` server: `check_route`, `load_route`, `plan_route`, `name_trip`, `save_route`. Without the router's Google key (`router_status` `features`), the traffic and stop checks are skipped: say so, and check the stops' websites yourself.

## Input

`/check-route <info>`: which route, and the departure: a date and time, or "now" (default when the ride is today). Optionally the average speed (default 55 km/h), used to estimate when each part is ridden.

The route is either:
- a GPX file in the routes folder: pass its path relative to that folder; a multi-day trip is one file with a track per day: pass `day`, the day that is ridden;
- with the DMD HUB integration on (`router_status` `dmd_hub_integration`), the rider's version in DMD HUB, when they changed it there: read it with the `dmd-hub` skill (`download.js`), then `load_route` with its name, tracks and waypoints, and check the route_id of the day that is ridden.

When it is unclear which version is current, compare the GPX file with `list.js` from `dmd-hub` (`modified`) and ask.

## Procedure

1. Call `check_route` with `path` (and `day` for a multi-day trip) or `route_id`, `depart` and, if given, `average_kmh`. Passing times are estimated from the average speed, plus the time spent at stops.
2. Recheck every stop in `stops` (waypoints with a place or a stop time, such as lunch):
   - `status` must be OPERATIONAL, `open_on_arrival` and `open_long_enough` true at the `arrive` time, which includes the riding and earlier stops. Holidays and exceptions are only in Google's hours (`hours_include_exceptions`) for the coming week.
   - Always check the place's `website` and socials again for annual closing or vacation ("congés", "vacances", "verlof", "Betriebsurlaub", "closed from ... to ...") around the ride date, and for changed opening hours, even when Google says it's open. Mention what you found and where.
   - A stop that is closed, or can't be confirmed open, is something to fix: propose another place with `find_places` around the same km (with the ride's `depart` and `average_kmh`), or a packed lunch.
   - On a multi-day trip the day's end is usually the accommodation (its place id is kept in the GPX, as a waypoint of the day that ends there): check it's still OPERATIONAL, its website for seasonal closing on that date, and whether check-in or reception hours fit the `arrive` time.
3. Report, ordered along the route by km:
   - **Stops**: name, arrival time, whether it's open then, and what the website or socials say.
   - **Roadworks and closures** (`roadworks.items`): what, where (km), from and until, severity. Mention which sources answered (`roadworks.sources`): GIPOD covers Flanders with dates; Trafiroutes covers Wallonia (works planned from now until the ride, without exact dates, plus current works and incidents when the ride is within a day); TomTom adds roadworks, closures, and traffic jams when configured. Without TomTom, outside Belgium only the Google check applies.
   - **Traffic** (`traffic.slow_sections`): expected delays with km, time and delay. `traffic.deviations` mean Google would not follow the route there: often a closure, one-way street or turn restriction.
   - **Sun** (`sun`): parts ridden in the dark or into a low sun, with sunrise and sunset.
4. If something needs fixing, propose the change: which part, why, and what instead. Once the rider agrees:
   - re-plan with an `avoid` bbox around the problem (`avoid_bbox` from slow sections, about 300 m around roadworks), other via points or another stop, keeping the rest of the route;
   - when the route was edited in DMD HUB and has no plan request behind it, rebuild it with `plan_route`, using points along the rider's version as via points, so it follows their choices except where it must change;
   - check again, save under the same name (`save_route` with every day's route_id in order, the other days from `load_route` of the file, which also confirms its name) and, with the DMD HUB integration on, replace the file in DMD HUB with the `dmd-hub` skill.
5. With `depart` "now", Google uses live traffic, so today's closures and jams show up. Further ahead it uses historical patterns, which don't know about one-off events.
