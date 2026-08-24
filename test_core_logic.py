import unittest

from core_logic import get_aqi_category, validate_comparison_cities


class AQICategoryTests(unittest.TestCase):
    def test_category_boundaries(self):
        self.assertEqual(get_aqi_category(50), "Good")
        self.assertEqual(get_aqi_category(51), "Moderate")
        self.assertEqual(get_aqi_category(100), "Moderate")
        self.assertEqual(get_aqi_category(101), "Unhealthy for Sensitive Groups")
        self.assertEqual(get_aqi_category(150), "Unhealthy for Sensitive Groups")
        self.assertEqual(get_aqi_category(151), "Unhealthy")
        self.assertEqual(get_aqi_category(200), "Unhealthy")
        self.assertEqual(get_aqi_category(201), "Very Unhealthy")
        self.assertEqual(get_aqi_category(300), "Very Unhealthy")
        self.assertEqual(get_aqi_category(301), "Hazardous")


class ComparisonValidationTests(unittest.TestCase):
    def test_compare_requires_two_to_five_known_cities(self):
        configured = {"Mumbai": (19.0, 72.0), "Delhi": (28.0, 77.0), "Pune": (18.0, 73.0), "Chennai": (13.0, 80.0), "Kolkata": (22.0, 88.0), "Bangalore": (12.0, 77.0)}
        with self.assertRaises(ValueError):
            validate_comparison_cities(["Mumbai"], configured)
        with self.assertRaises(ValueError):
            validate_comparison_cities(["Mumbai", "Delhi", "Pune", "Chennai", "Kolkata", "Bangalore"], configured)
        with self.assertRaises(ValueError):
            validate_comparison_cities(["Mumbai", "Atlantis"], configured)


if __name__ == "__main__":
    unittest.main()