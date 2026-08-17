"""Unit tests for scc.collectors.

These tests exercise the pure parsing helpers against synthetic /proc-style
text fixtures (deterministic, no dependency on live host state) and confirm
that the public get_* functions degrade gracefully -- returning an explicit
unavailable marker rather than raising -- when a required file or command is
simulated as missing.
"""

from __future__ import annotations

import unittest

from scc import collectors


class ParserTests(unittest.TestCase):
    def test_parse_uptime(self):
        uptime, idle = collectors._parse_uptime("12345.67 6789.01\n")
        self.assertAlmostEqual(uptime, 12345.67)
        self.assertAlmostEqual(idle, 6789.01)

    def test_parse_loadavg(self):
        load1, load5, load15 = collectors._parse_loadavg("0.50 0.60 0.70 1/200 12345\n")
        self.assertEqual((load1, load5, load15), (0.50, 0.60, 0.70))

    def test_parse_meminfo(self):
        text = (
            "MemTotal:       16000000 kB\n"
            "MemFree:         2000000 kB\n"
            "MemAvailable:    8000000 kB\n"
            "Buffers:          100000 kB\n"
            "Cached:          500000 kB\n"
            "SwapTotal:       2000000 kB\n"
            "SwapFree:        2000000 kB\n"
        )
        values = collectors._parse_meminfo(text)
        self.assertEqual(values["MemTotal"], 16000000)
        self.assertEqual(values["SwapFree"], 2000000)

    def test_parse_cpuinfo(self):
        text = (
            "processor\t: 0\n"
            "model name\t: Test CPU\n"
            "physical id\t: 0\n"
            "core id\t: 0\n"
            "\n"
            "processor\t: 1\n"
            "model name\t: Test CPU\n"
            "physical id\t: 0\n"
            "core id\t: 1\n"
        )
        parsed = collectors._parse_cpuinfo(text)
        self.assertEqual(parsed["model_name"], "Test CPU")
        self.assertEqual(parsed["logical_count"], 2)
        self.assertEqual(parsed["physical_core_count"], 2)

    def test_parse_mounts(self):
        text = (
            "/dev/sda1 / ext4 rw,relatime 0 0\n"
            "proc /proc proc rw,nosuid 0 0\n"
            "tmpfs /run tmpfs rw 0 0\n"
        )
        entries = collectors._parse_mounts(text)
        self.assertEqual(len(entries), 3)
        self.assertEqual(entries[0]["mountpoint"], "/")
        self.assertEqual(entries[1]["fstype"], "proc")

    def test_parse_net_dev(self):
        text = (
            "Inter-|   Receive                                                |  Transmit\n"
            " face |bytes    packets errs drop fifo frame compressed multicast|"
            "bytes    packets errs drop fifo colls carrier compressed\n"
            "    lo: 1000     10    0    0    0     0          0         0     "
            "1000     10    0    0    0     0       0          0\n"
            "  eth0: 5000     50    1    0    0     0          0         0     "
            "6000     60    2    0    0     0       0          0\n"
        )
        interfaces = collectors._parse_net_dev(text)
        names = {i["interface"] for i in interfaces}
        self.assertIn("lo", names)
        self.assertIn("eth0", names)
        eth0 = next(i for i in interfaces if i["interface"] == "eth0")
        self.assertEqual(eth0["rx_bytes"], 5000)
        self.assertEqual(eth0["tx_bytes"], 6000)
        self.assertEqual(eth0["rx_errors"], 1)

    def test_parse_proc_stat(self):
        # Command name may itself contain spaces/parens; the parser must use
        # the outermost parens rather than the first/last whitespace token.
        text = (
            "123 (some proc) S 1 123 123 0 -1 4194304 100 0 0 0 "
            "1500 500 0 0 20 0 4 0 999 0 0 0 0 0 0 0 0 0 0 0 0 0 0 17 0 0 0 0 0 0"
        )
        comm, utime, stime = collectors._parse_proc_stat(text)
        self.assertEqual(comm, "some proc")
        self.assertEqual(utime, 1500)
        self.assertEqual(stime, 500)

    def test_parse_proc_status_rss(self):
        text = "Name:\tbash\nVmRSS:\t   4321 kB\nThreads:\t1\n"
        rss = collectors._parse_proc_status_rss(text)
        self.assertEqual(rss, 4321)

    def test_parse_os_release(self):
        text = 'NAME="Ubuntu"\nVERSION="22.04"\nPRETTY_NAME="Ubuntu 22.04 LTS"\n'
        parsed = collectors._parse_os_release(text)
        self.assertEqual(parsed["NAME"], "Ubuntu")
        self.assertEqual(parsed["PRETTY_NAME"], "Ubuntu 22.04 LTS")


class GracefulDegradationTests(unittest.TestCase):
    """Confirm collectors return an explicit unavailable marker, never raise,
    when a required file or command is simulated as missing."""

    def test_uptime_missing_file(self):
        result = collectors.get_uptime(path="/nonexistent/path/uptime")
        self.assertFalse(result["available"])
        self.assertIn("reason", result)

    def test_memory_missing_file(self):
        result = collectors.get_memory_info(path="/nonexistent/path/meminfo")
        self.assertFalse(result["available"])

    def test_disk_missing_file(self):
        result = collectors.get_disk_info(mounts_path="/nonexistent/path/mounts")
        self.assertFalse(result["available"])

    def test_network_missing_file(self):
        result = collectors.get_network_info(path="/nonexistent/path/net_dev")
        self.assertFalse(result["available"])

    def test_battery_missing_dir(self):
        result = collectors.get_battery_info(power_supply_dir="/nonexistent/power_supply")
        self.assertFalse(result["available"])

    def test_thermal_missing_dir(self):
        result = collectors.get_thermal_info(thermal_dir="/nonexistent/thermal")
        self.assertFalse(result["available"])

    def test_run_command_missing_binary(self):
        stdout, error = collectors._run_command(["definitely-not-a-real-command-xyz"])
        self.assertIsNone(stdout)
        self.assertIn("not found", error)

    def test_top_processes_missing_proc_dir_falls_back_without_raising(self):
        result = collectors.get_top_processes(proc_dir="/nonexistent/proc")
        self.assertIn("available", result)


class LiveHostSmokeTests(unittest.TestCase):
    """Non-strict smoke checks against the real host. These only assert the
    functions run without raising and return the documented shape; they do
    not assert particular values since host state varies."""

    def test_hostname_does_not_raise(self):
        result = collectors.get_hostname()
        self.assertIn("available", result)

    def test_cpu_info_does_not_raise(self):
        result = collectors.get_cpu_info()
        self.assertIn("available", result)

    def test_memory_info_does_not_raise(self):
        result = collectors.get_memory_info()
        self.assertIn("available", result)

    def test_failed_services_does_not_raise(self):
        result = collectors.get_failed_services()
        self.assertIn("available", result)


if __name__ == "__main__":
    unittest.main()
