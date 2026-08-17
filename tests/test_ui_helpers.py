"""Unit tests for the pure, non-curses-dependent helpers in scc.ui.

These exercise formatting, progress-bar rendering, and delta/rate math
directly, without touching an actual terminal or the curses module's
screen state.
"""

from __future__ import annotations

import unittest

from scc import ui


class FormatBytesTests(unittest.TestCase):
    def test_none_is_na(self):
        self.assertEqual(ui.format_bytes(None), "n/a")

    def test_negative_is_na(self):
        self.assertEqual(ui.format_bytes(-5), "n/a")

    def test_zero_bytes(self):
        self.assertEqual(ui.format_bytes(0), "0B")

    def test_small_bytes(self):
        self.assertEqual(ui.format_bytes(512), "512B")

    def test_kibibytes(self):
        self.assertEqual(ui.format_bytes(1536), "1.5KiB")

    def test_mebibytes(self):
        self.assertEqual(ui.format_bytes(5 * 1024 * 1024), "5.0MiB")

    def test_gibibytes(self):
        self.assertEqual(ui.format_bytes(2 * 1024 ** 3), "2.0GiB")


class FormatRateTests(unittest.TestCase):
    def test_none_is_na(self):
        self.assertEqual(ui.format_rate(None), "n/a")

    def test_rate_suffix(self):
        self.assertEqual(ui.format_rate(2048), "2.0KiB/s")


class FormatPercentTests(unittest.TestCase):
    def test_none_is_na(self):
        self.assertEqual(ui.format_percent(None), "n/a")

    def test_formats_one_decimal(self):
        self.assertEqual(ui.format_percent(42.567), " 42.6%")


class FormatDurationTests(unittest.TestCase):
    def test_none_is_na(self):
        self.assertEqual(ui.format_duration(None), "n/a")

    def test_negative_is_na(self):
        self.assertEqual(ui.format_duration(-1), "n/a")

    def test_seconds_only(self):
        self.assertEqual(ui.format_duration(42), "42s")

    def test_minutes_and_seconds(self):
        self.assertEqual(ui.format_duration(90), "1m 30s")

    def test_hours_and_minutes(self):
        self.assertEqual(ui.format_duration(3661), "1h 1m")

    def test_days(self):
        self.assertEqual(ui.format_duration(90000), "1d 1h 0m")


class ProgressBarTests(unittest.TestCase):
    def test_none_percent_is_unknown_bar(self):
        bar = ui.make_progress_bar(None, width=10)
        self.assertEqual(bar, "[????????]")

    def test_zero_percent_is_empty(self):
        bar = ui.make_progress_bar(0, width=10)
        self.assertEqual(bar, "[--------]")

    def test_full_percent_is_full(self):
        bar = ui.make_progress_bar(100, width=10)
        self.assertEqual(bar, "[########]")

    def test_half_percent_is_half_filled(self):
        bar = ui.make_progress_bar(50, width=10)
        self.assertEqual(bar.count("#"), 4)

    def test_clamps_out_of_range_values(self):
        over = ui.make_progress_bar(150, width=10)
        under = ui.make_progress_bar(-20, width=10)
        self.assertEqual(over, "[########]")
        self.assertEqual(under, "[--------]")

    def test_minimum_width_enforced(self):
        bar = ui.make_progress_bar(50, width=1)
        self.assertTrue(bar.startswith("[") and bar.endswith("]"))


class ComputeRateTests(unittest.TestCase):
    def test_no_prior_sample_returns_none(self):
        self.assertIsNone(ui.compute_rate(None, 100, 1.0))

    def test_no_current_sample_returns_none(self):
        self.assertIsNone(ui.compute_rate(100, None, 1.0))

    def test_non_positive_elapsed_returns_none(self):
        self.assertIsNone(ui.compute_rate(100, 200, 0))
        self.assertIsNone(ui.compute_rate(100, 200, -1))

    def test_counter_reset_returns_none(self):
        self.assertIsNone(ui.compute_rate(1000, 500, 1.0))

    def test_normal_delta(self):
        self.assertAlmostEqual(ui.compute_rate(1000, 3000, 2.0), 1000.0)

    def test_zero_delta(self):
        self.assertEqual(ui.compute_rate(1000, 1000, 1.0), 0.0)


class StatusColorNameTests(unittest.TestCase):
    def test_known_statuses(self):
        self.assertEqual(ui.status_color_name("OK"), "ok")
        self.assertEqual(ui.status_color_name("WARN"), "warn")
        self.assertEqual(ui.status_color_name("ERROR"), "error")

    def test_unknown_status_defaults_to_unknown(self):
        self.assertEqual(ui.status_color_name("UNKNOWN"), "unknown")
        self.assertEqual(ui.status_color_name("garbage"), "unknown")


class TruncateTests(unittest.TestCase):
    def test_short_text_unchanged(self):
        self.assertEqual(ui.truncate("hi", 10), "hi")

    def test_exact_width_unchanged(self):
        self.assertEqual(ui.truncate("hello", 5), "hello")

    def test_long_text_truncated_with_ellipsis(self):
        result = ui.truncate("hello world", 8)
        self.assertEqual(len(result), 8)
        self.assertTrue(result.endswith("…"))

    def test_zero_width_is_empty(self):
        self.assertEqual(ui.truncate("hello", 0), "")


class SampleStoreNetworkRateTests(unittest.TestCase):
    def test_first_sample_has_no_rate(self):
        store = ui.SampleStore()
        net_info = {
            "available": True,
            "interfaces": [
                {"interface": "eth0", "is_loopback": False, "rx_bytes": 1000, "tx_bytes": 2000}
            ],
        }
        store.update(net_info, now=100.0)
        self.assertIsNone(store.net_rates["eth0"]["rx_rate"])
        self.assertIsNone(store.net_rates["eth0"]["tx_rate"])

    def test_second_sample_computes_rate_from_delta(self):
        store = ui.SampleStore()
        first = {
            "available": True,
            "interfaces": [
                {"interface": "eth0", "is_loopback": False, "rx_bytes": 1000, "tx_bytes": 2000}
            ],
        }
        second = {
            "available": True,
            "interfaces": [
                {"interface": "eth0", "is_loopback": False, "rx_bytes": 3000, "tx_bytes": 2500}
            ],
        }
        store.update(first, now=100.0)
        store.update(second, now=102.0)
        self.assertAlmostEqual(store.net_rates["eth0"]["rx_rate"], 1000.0)
        self.assertAlmostEqual(store.net_rates["eth0"]["tx_rate"], 250.0)

    def test_unavailable_net_info_yields_no_rates(self):
        store = ui.SampleStore()
        store.update({"available": False, "reason": "x"}, now=1.0)
        self.assertEqual(store.net_rates, {})


class SampleStoreCpuTests(unittest.TestCase):
    def test_no_line_yields_no_percent(self):
        store = ui.SampleStore()
        store.update_cpu(None)
        self.assertIsNone(store.cpu_percent)

    def test_first_sample_yields_no_percent(self):
        store = ui.SampleStore()
        store.update_cpu("cpu  1000 0 500 8000 0 0 0 0 0 0\n")
        self.assertIsNone(store.cpu_percent)

    def test_second_sample_computes_percent_from_delta(self):
        store = ui.SampleStore()
        store.update_cpu("cpu  1000 0 500 8000 0 0 0 0 0 0\n")
        # total delta = 1000, idle delta = 500 -> 50% busy
        store.update_cpu("cpu  1500 0 500 8500 0 0 0 0 0 0\n")
        self.assertAlmostEqual(store.cpu_percent, 50.0)

    def test_malformed_line_yields_no_percent(self):
        store = ui.SampleStore()
        store.update_cpu("cpu  not numbers here\n")
        self.assertIsNone(store.cpu_percent)


if __name__ == "__main__":
    unittest.main()
