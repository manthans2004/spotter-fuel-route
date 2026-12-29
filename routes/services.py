"""Fuel-route planning: station loading, routing, cheapest-in-reach stops.

Assumptions (documented in README):
- Vehicle range 500 miles, 10 mpg -> 50 gallon usable tank.
- Vehicle starts with an empty tank, so all fuel for the trip is bought
  at stops on the route and counted in the total cost.
- The CSV has no coordinates, only city/state. Station position is the
  city centre from the bundled US city coordinates file; detour distance
  off the route is therefore approximate and not added to the route.
"""
import csv
import math
from dataclasses import dataclass
from functools import lru_cache

import requests
from django.conf import settings

RANGE_MILES = 500.0
MPG = 10.0
TANK_GALLONS = RANGE_MILES / MPG
MAX_DETOUR_MILES = 25.0
EARTH_RADIUS_MILES = 3958.8


@dataclass
class Station:
    name: str
    address: str
    city: str
    state: str
    price: float
    lat: float
    lng: float
    mile_marker: float = 0.0
    detour_miles: float = 0.0


def haversine_miles(lat1, lng1, lat2, lng2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_MILES * math.asin(math.sqrt(a))


@lru_cache(maxsize=1)
def load_city_coords():
    coords = {}
    with open(settings.CITY_COORDS_PATH, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            coords[(row["City"].strip().lower(), row["State"])] = (
                float(row["Latitude"]), float(row["Longitude"]))
    return coords


@lru_cache(maxsize=1)
def load_stations():
    """Cheapest station per city (same coordinates), loaded once."""
    coords = load_city_coords()
    best = {}
    with open(settings.FUEL_CSV_PATH, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            key = (row["City"].strip().lower(), row["State"].strip())
            if key not in coords:
                continue  # e.g. Canadian rows with no US coordinates
            try:
                price = float(row["Retail Price"])
            except (TypeError, ValueError):
                continue
            if key not in best or price < best[key].price:
                lat, lng = coords[key]
                best[key] = Station(
                    name=row["Truckstop Name"].strip(),
                    address=row["Address"].strip(),
                    city=row["City"].strip(),
                    state=row["State"].strip(),
                    price=price, lat=lat, lng=lng)
    return tuple(best.values())


def geocode(place):
    """Resolve 'City, ST' from bundled data first; Nominatim as fallback."""
    text = place.strip()
    if "," in text:
        city, _, state = text.rpartition(",")
        hit = load_city_coords().get((city.strip().lower(), state.strip().upper()))
        if hit:
            return hit[0], hit[1], text
    resp = requests.get(
        f"{settings.NOMINATIM_BASE_URL}/search",
        params={"q": text, "format": "json", "limit": 1, "countrycodes": "us"},
        headers={"User-Agent": "spotter-fuel-route-assessment/1.0"},
        timeout=10)
    resp.raise_for_status()
    results = resp.json()
    if not results:
        raise ValueError(f"Could not find location: {place}")
    return float(results[0]["lat"]), float(results[0]["lon"]), results[0].get("display_name", text)


def fetch_route(start, finish):
    """One OSRM routing call. Returns (distance_miles, duration_s, coords)."""
    (slat, slng), (flat, flng) = start, finish
    url = (f"{settings.OSRM_BASE_URL}/route/v1/driving/"
           f"{slng},{slat};{flng},{flat}")
    resp = requests.get(url, params={"overview": "full", "geometries": "geojson"},
                        timeout=15)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != "Ok" or not data.get("routes"):
        raise ValueError("No driving route found between those locations")
    route = data["routes"][0]
    coords = [(lat, lng) for lng, lat in route["geometry"]["coordinates"]]
    return route["distance"] / 1609.344, route["duration"], coords


def stations_along_route(coords, max_detour=MAX_DETOUR_MILES):
    """Assign each near-route station a mile marker along the route."""
    # Cumulative distance at each route vertex; sample vertices for speed.
    cumulative = [0.0]
    for (la1, lo1), (la2, lo2) in zip(coords, coords[1:]):
        cumulative.append(cumulative[-1] + haversine_miles(la1, lo1, la2, lo2))
    samples = [(coords[i][0], coords[i][1], cumulative[i])
               for i in range(len(coords))
               if i == 0 or cumulative[i] - cumulative[i - 1] >= 0]
    # Thin samples to roughly one per 5 miles to keep matching fast.
    thinned, last = [], -10.0
    for lat, lng, mile in samples:
        if mile - last >= 5.0:
            thinned.append((lat, lng, mile))
            last = mile
    if samples and thinned[-1] != samples[-1]:
        thinned.append(samples[-1])

    lat_lo = min(c[0] for c in coords) - 0.5
    lat_hi = max(c[0] for c in coords) + 0.5
    lng_lo = min(c[1] for c in coords) - 0.5
    lng_hi = max(c[1] for c in coords) + 0.5
    matched = []
    for st in load_stations():
        if not (lat_lo <= st.lat <= lat_hi and lng_lo <= st.lng <= lng_hi):
            continue
        best_mile, best_dist = None, max_detour
        for lat, lng, mile in thinned:
            if abs(lat - st.lat) > 0.5 or abs(lng - st.lng) > 0.5:
                continue
            d = haversine_miles(lat, lng, st.lat, st.lng)
            if d < best_dist:
                best_dist, best_mile = d, mile
        if best_mile is not None:
            matched.append(Station(**{**st.__dict__, "mile_marker": round(best_mile, 1),
                                      "detour_miles": round(best_dist, 1)}))
    matched.sort(key=lambda s: (s.mile_marker, s.price))
    # Keep only the cheapest station at each mile marker.
    deduped = []
    for st in matched:
        if deduped and deduped[-1].mile_marker == st.mile_marker:
            continue
        deduped.append(st)
    return deduped


def plan_stops(stations, total_miles, range_miles=RANGE_MILES, mpg=MPG):
    """Cheapest-in-reach greedy: at each stop, look ahead within range for
    cheaper fuel; buy only enough to reach it, otherwise fill the tank.
    Destination acts as a zero-price station. Returns list of stop dicts."""
    tank = range_miles / mpg
    # Usable stations: first stop must be reachable on an empty tank start,
    # i.e. near the start; later gaps must not exceed the range.
    usable = [s for s in stations if s.mile_marker < total_miles]
    if not usable:
        raise ValueError("No fuel stations found near this route")
    if usable[0].mile_marker > 50:
        raise ValueError("No fuel station near the start of this route")
    stops, fuel, idx = [], 0.0, 0
    # Start at the cheapest station near the start (within 25 miles if one
    # exists, else within 50). Its city-centre position is approximate, so
    # plan from mile 0 at that station's price: total gallons bought then
    # equals total distance / mpg, with no uncounted opening miles.
    start_candidates = [s for s in usable if s.mile_marker <= 25] or \
        [s for s in usable if s.mile_marker <= 50]
    chosen = min(start_candidates, key=lambda s: s.price)
    idx = usable.index(chosen)
    current = Station(**{**chosen.__dict__, "mile_marker": 0.0})
    usable = usable[:idx] + [current] + usable[idx + 1:]
    while True:
        remaining = total_miles - current.mile_marker
        # Find first cheaper station (or destination) within range.
        target_mile, cheaper = total_miles, None
        for nxt in usable[idx + 1:]:
            if nxt.mile_marker - current.mile_marker > range_miles:
                break
            if nxt.price < current.price:
                cheaper = nxt
                target_mile = nxt.mile_marker
                break
        if cheaper is None and remaining > range_miles:
            # No cheaper fuel in reach and destination too far: fill up,
            # then drive to the cheapest station reachable on a full tank.
            reachable = [s for s in usable[idx + 1:]
                         if s.mile_marker - current.mile_marker <= range_miles]
            if not reachable:
                raise ValueError(
                    f"No fuel station within {range_miles:.0f} miles after "
                    f"{current.city}, {current.state}")
            buy = tank - fuel
            nxt = min(reachable, key=lambda s: s.price)
            # Prefer the farthest cheap option: cheapest, then farthest.
            nxt = max((s for s in reachable if s.price == nxt.price),
                      key=lambda s: s.mile_marker)
            stops.append((current, buy))
            fuel = fuel + buy - (nxt.mile_marker - current.mile_marker) / mpg
            current, idx = nxt, usable.index(nxt)
            continue
        needed = min(tank, (target_mile - current.mile_marker) / mpg)
        buy = max(0.0, needed - fuel)
        if buy > 0.001:
            stops.append((current, buy))
            fuel += buy
        if cheaper is None:  # destination reached on this purchase
            break
        fuel -= (cheaper.mile_marker - current.mile_marker) / mpg
        current, idx = cheaper, usable.index(cheaper)
    return [{"name": s.name, "address": s.address, "city": s.city,
             "state": s.state, "latitude": s.lat, "longitude": s.lng,
             "price_per_gallon": round(s.price, 3),
             "mile_marker": s.mile_marker, "detour_miles": s.detour_miles,
             "gallons": round(g, 2), "cost": round(g * s.price, 2)}
            for s, g in stops]


def plan_route(start_text, finish_text):
    slat, slng, start_label = geocode(start_text)
    flat, flng, finish_label = geocode(finish_text)
    if haversine_miles(slat, slng, flat, flng) < 1.0:
        raise ValueError("Start and finish must be different locations.")
    distance, duration, coords = fetch_route((slat, slng), (flat, flng))
    stations = stations_along_route(coords)
    stops = plan_stops(stations, distance)
    return {
        "start": {"query": start_text, "label": start_label,
                  "latitude": slat, "longitude": slng},
        "finish": {"query": finish_text, "label": finish_label,
                   "latitude": flat, "longitude": flng},
        "distance_miles": round(distance, 1),
        "duration_hours": round(duration / 3600, 2),
        "assumptions": {"max_range_miles": RANGE_MILES, "mpg": MPG,
                        "tank_gallons": TANK_GALLONS,
                        "starting_fuel": "empty tank; all trip fuel is bought at the listed stops"},
        "fuel_stops": stops,
        "total_gallons": round(sum(s["gallons"] for s in stops), 2),
        "total_fuel_cost": round(sum(s["cost"] for s in stops), 2),
        "route_geometry": {"type": "LineString",
                           "coordinates": [[lng, lat] for lat, lng in coords]},
        "routing_api_calls": 1,
    }
