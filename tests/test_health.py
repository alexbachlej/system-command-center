"""Unit tests for scc.health.

Exercises every evaluate_* function's documented thresholds, including the
exact boundary values, and confirms UNKNOWN is returned (never a crash or a
false OK) when the underlying collector data is missing or malformed.
"""

from __future__ import annotations

import unittest

from scc import health


class EvaluateCpuLoadTests(unittest.TestCase):
    def _cpu_info(self, load1: float, cpu_count: int = 4) -> dict:
        return {
            "available": True,
            "logical_count": cpu_count,
            "load_average": {"1min": load1, "5min": load1, "15min": load1},
        }

    def test_unavailable_cpu_info_is_unknown(self):
        result = health.evaluate_cpu_load({"available": False})
        self.assertEqual(result["status"], health.UNKNOWN)

    def test_missing_load_average_is_unknown(self):
        result = health.evaluate_cpu_load({"available": True, "logical_count": 4, "load_average": None})
        self.assertEqual(result["status"], health.UNKNOWN)

    def test_below_threshold_is_ok(self):
        result = health.evaluate_cpu_load(self._cpu_info(2.79, cpu_count=4))  # ratio 0.6975
        self.assertEqual(result["status"], health.OK)

    def test_at_warn_boundary(self):
        result = health.evaluate_cpu_load(self._cpu_info(2.8, cpu_count=4))  # ratio == 0.7
        self.assertEqual(result["status"], health.WARN)

    def test_at_error_boundary(self):
        result = health.evaluate_cpu_load(self._cpu_info(4.0, cpu_count=4))  # ratio == 1.0
        self.assertEqual(result["status"], health.ERROR)

    def test_above_error_boundary(self):
        result = health.evaluate_cpu_load(self._cpu_info(8.0, cpu_count=4))
        self.assertEqual(result["status"], health.ERROR)


class EvaluateMemoryTests(unittest.TestCase):
    def test_unavailable_is_unknown(self):
        result = health.evaluate_memory({"available": False})
        self.assertEqual(result["status"], health.UNKNOWN)

    def test_none_percent_is_unknown(self):
        result = health.evaluate_memory({"available": True, "percent_used": None})
        self.assertEqual(result["status"], health.UNKNOWN)

    def test_below_warn_is_ok(self):
        result = health.evaluate_memory({"available": True, "percent_used": 74.9})
        self.assertEqual(result["status"], health.OK)

    def test_at_warn_boundary(self):
        result = health.evaluate_memory({"available": True, "percent_used": 75})
        self.assertEqual(result["status"], health.WARN)

    def test_at_error_boundary(self):
        result = health.evaluate_memory({"available": True, "percent_used": 90})
        self.assertEqual(result["status"], health.ERROR)


class EvaluateDiskTests(unittest.TestCase):
    def test_unavailable_is_unknown(self):
        result = health.evaluate_disk({"available": False})
        self.assertEqual(result["status"], health.UNKNOWN)

    def test_below_warn_is_ok(self):
        result = health.evaluate_disk({"available": True, "percent_used": 79.9})
        self.assertEqual(result["status"], health.OK)

    def test_at_warn_boundary(self):
        result = health.evaluate_disk({"available": True, "percent_used": 80})
        self.assertEqual(result["status"], health.WARN)

    def test_at_error_boundary(self):
        result = health.evaluate_disk({"available": True, "percent_used": 95})
        self.assertEqual(result["status"], health.ERROR)


class EvaluateBatteryTests(unittest.TestCase):
    def test_no_battery_present_is_unknown(self):
        result = health.evaluate_battery({"available": False})
        self.assertEqual(result["status"], health.UNKNOWN)

    def test_empty_battery_list_is_unknown(self):
        result = health.evaluate_battery({"available": True, "batteries": []})
        self.assertEqual(result["status"], health.UNKNOWN)

    def test_charging_is_ok_regardless_of_capacity(self):
        info = {"available": True, "batteries": [{"name": "BAT0", "capacity_percent": 5, "status": "Charging"}]}
        result = health.evaluate_battery(info)
        self.assertEqual(result["status"], health.OK)

    def test_discharging_low_is_warn(self):
        info = {"available": True, "batteries": [{"name": "BAT0", "capacity_percent": 15, "status": "Discharging"}]}
        result = health.evaluate_battery(info)
        self.assertEqual(result["status"], health.WARN)

    def test_discharging_critical_is_error(self):
        info = {"available": True, "batteries": [{"name": "BAT0", "capacity_percent": 5, "status": "Discharging"}]}
        result = health.evaluate_battery(info)
        self.assertEqual(result["status"], health.ERROR)

    def test_worst_of_multiple_batteries_wins(self):
        info = {
            "available": True,
            "batteries": [
                {"name": "BAT0", "capacity_percent": 80, "status": "Discharging"},
                {"name": "BAT1", "capacity_percent": 5, "status": "Discharging"},
            ],
        }
        result = health.evaluate_battery(info)
        self.assertEqual(result["status"], health.ERROR)
        self.assertIn("BAT1", result["message"])


class EvaluateFailedServicesTests(unittest.TestCase):
    def test_unavailable_is_unknown(self):
        result = health.evaluate_failed_services({"available": False})
        self.assertEqual(result["status"], health.UNKNOWN)

    def test_zero_failed_is_ok(self):
        result = health.evaluate_failed_services({"available": True, "failed_count": 0})
        self.assertEqual(result["status"], health.OK)

    def test_any_failed_is_error(self):
        result = health.evaluate_failed_services({"available": True, "failed_count": 2})
        self.assertEqual(result["status"], health.ERROR)
        self.assertIn("2", result["message"])


if __name__ == "__main__":
    unittest.main()
