# Spotter Fuel Route API

Django REST API for the Spotter backend assessment: given a start and finish
location within the USA, it returns the driving route (GeoJSON, ready to draw
on a map), cost-effective fuel stops along the way, and the total fuel cost.

## Assumptions
- Vehicle maximum range **500 miles**, fuel efficiency **10 mpg**
  (50-gallon usable tank).
- The vehicle **starts with an empty tank**, so all fuel for the trip is
  bought at the listed stops and counted in the total.
- The supplied CSV has city/state but no coordinates, so a station's position
  is its city centre (bundled `data/us_city_coordinates.csv`, derived from a
  public US cities dataset). Detour distance is reported per stop but not
  added to the route distance. The first stop is the cheapest station near
  the start, planned from mile 0 at its price, so total gallons bought
  always equals distance / 10 mpg.

## How it works
1. Start/finish are resolved from the bundled city data (Nominatim fallback
   for free-text places).
2. **One routing API call** to the free OSRM demo server returns distance,
   duration and route geometry.
3. Fuel stations from the CSV (cheapest per city, loaded once and cached)
   within 25 miles of the route get a mile marker along it.
4. Cheapest-in-reach planning: at each stop, look ahead up to 500 miles for
   cheaper fuel and buy only enough to reach it; otherwise fill the tank
   and head to the cheapest reachable station. The destination acts as a
   zero-price station, so no excess fuel is bought at the end.

## Run

Prerequisites: **Python 3.12 or newer** (required by Django 6.1.4), Git, and
internet access (the API makes one call to the free OSRM routing service).
Check with `python3 --version`.

```bash
git clone https://github.com/manthans2004/spotter-fuel-route.git
cd spotter-fuel-route
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver
```

(On Windows, use `.venv\Scripts\python` instead of `.venv/bin/python`.)

The server then runs at `http://127.0.0.1:8000/` — keep that terminal open.

Try it in a browser:
`http://127.0.0.1:8000/api/route/?start=Dallas,%20TX&finish=Denver,%20CO`

Or in Postman: **Import** `postman_collection.json` from this repo, open the
**Medium route** request (Dallas, TX → Denver, CO) and click **Send**.
Expected result: about 796.2 miles, 5 fuel stops, 79.62 gallons,
`total_fuel_cost` $217.88 and `routing_api_calls: 1`.

## API
`POST /api/route/` (GET with query params also works)
```json
{"start": "Dallas, TX", "finish": "Denver, CO"}
```
Response: start/finish, `distance_miles`, `duration_hours`, assumptions,
`fuel_stops` (name, city/state, coordinates, price, mile marker, gallons,
cost), `total_gallons`, `total_fuel_cost`, `route_geometry` (GeoJSON
LineString) and `routing_api_calls: 1`.

Example results (live OSRM): Chicago→Indianapolis 177 mi, 1 stop, $54.26;
Dallas→Denver 796 mi, 5 stops, $217.88; New York→Los Angeles 2,794 mi,
17 stops, $845.54.

## Tests
```bash
.venv/bin/python manage.py test routes
```
14 tests covering the stop-planning algorithm (short trip,
buy-less-at-expensive-stop, range gaps, first-stop fuel accounting), CSV
loading, unknown-place rejection, API validation, and rendering the route
endpoint in a browser (`Accept: text/html`).

## Trade-offs / next steps
- Greedy cheapest-in-reach is optimal for this classic gas-station problem
  when station positions are exact; here positions are city-centre
  approximations, so results are near-optimal.
- Very small purchases can appear when a slightly cheaper station is close;
  a minimum-purchase threshold would make stops more practical.
- Route/station matching could be sped up further with a spatial index and
  response caching. Observed locally: ~1s for Dallas→Denver and ~3–4s for
  New York→Los Angeles, mostly the routing call and geometry size
  (the long route returns ~35k geometry points).
