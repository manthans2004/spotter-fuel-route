from unittest.mock import patch
from django.test import SimpleTestCase
from rest_framework.test import APIClient
from .services import Station, geocode, haversine_miles, load_stations, plan_stops

def st(city, price, mile):
    return Station(name=city, address="", city=city, state="TX", price=price,
                   lat=0, lng=0, mile_marker=mile)

class AlgorithmTests(SimpleTestCase):
    def test_short_trip_one_stop(self):
        stops = plan_stops([st("A", 3.0, 0)], 200)
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["gallons"], 20.0)
        self.assertEqual(stops[0]["cost"], 60.0)

    def test_buys_less_at_expensive_station(self):
        # Expensive start, cheap station 100 mi ahead, 600 mi trip.
        stops = plan_stops([st("Expensive", 5.0, 0), st("Cheap", 2.5, 100)], 600)
        self.assertEqual(stops[0]["gallons"], 10.0)   # only enough to reach Cheap
        self.assertEqual(stops[1]["gallons"], 50.0)   # fill up at Cheap
        self.assertEqual(round(sum(s["cost"] for s in stops), 2), 175.0)

    def test_gap_over_range_raises(self):
        with self.assertRaises(ValueError):
            plan_stops([st("A", 3.0, 0), st("B", 3.0, 900)], 1000)

    def test_first_stop_offset_still_counts_all_fuel(self):
        # Cheapest near-start station sits at mile 20 (city-centre approx):
        # total bought must still equal distance / mpg.
        stops = plan_stops([st("Near", 3.5, 0), st("Cheap", 3.0, 20)], 200)
        self.assertEqual(stops[0]["city"], "Cheap")
        self.assertEqual(round(sum(x["gallons"] for x in stops), 2), 20.0)

    def test_unknown_place_raises(self):
        with patch("routes.services.requests.get") as mock_get:
            mock_get.return_value.json.return_value = []
            mock_get.return_value.raise_for_status.return_value = None
            with self.assertRaises(ValueError):
                geocode("Zxqwvnotacity, ZZ")
            # Geocoding fallback is restricted to the USA.
            self.assertEqual(mock_get.call_args.kwargs["params"]["countrycodes"], "us")

    def test_no_station_near_start_raises(self):
        with self.assertRaises(ValueError):
            plan_stops([st("Far", 3.0, 200)], 600)

    def test_haversine_known_distance(self):
        # Chicago -> Indianapolis is roughly 165 miles straight-line.
        d = haversine_miles(41.878, -87.630, 39.768, -86.158)
        self.assertTrue(150 < d < 180)

    def test_csv_loads(self):
        stations = load_stations()
        self.assertGreater(len(stations), 3000)
        self.assertTrue(all(2.0 < s.price < 7.0 for s in stations))

class ApiTests(SimpleTestCase):
    def setUp(self):
        self.client = APIClient()

    def test_health(self):
        self.assertEqual(self.client.get("/api/health/").status_code, 200)

    def test_missing_params_400(self):
        self.assertEqual(self.client.post("/api/route/", {}, format="json").status_code, 400)

    def test_same_start_finish_400(self):
        r = self.client.post("/api/route/", {"start": "Dallas, TX", "finish": "Dallas, TX"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_same_start_finish_formatting_variant_400(self):
        r = self.client.post("/api/route/", {"start": "Dallas, TX", "finish": "dallas,tx"}, format="json")
        self.assertEqual(r.status_code, 400)

    @patch("routes.views.plan_route")
    def test_route_success_shape(self, mock_plan):
        mock_plan.return_value = {"distance_miles": 200, "total_fuel_cost": 60.0, "fuel_stops": []}
        r = self.client.post("/api/route/", {"start": "Chicago, IL", "finish": "Indianapolis, IN"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["total_fuel_cost"], 60.0)

    @patch("routes.views.plan_route")
    def test_route_browser_accept_html(self, mock_plan):
        # Regression: opening the GET route in a browser (Accept: text/html)
        # must render DRF's browsable API, not TemplateDoesNotExist.
        mock_plan.return_value = {"distance_miles": 796.2, "total_fuel_cost": 217.88, "fuel_stops": []}
        r = self.client.get("/api/route/", {"start": "Dallas, TX", "finish": "Denver, CO"},
                            HTTP_ACCEPT="text/html,application/xhtml+xml")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r["Content-Type"])
        self.assertContains(r, "217.88")
