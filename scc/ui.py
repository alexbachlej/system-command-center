"""Curses rendering layer for the System Command Center dashboard.

This module owns presentation: layout, panels, formatting, colors, and
sample-to-sample rate calculation. It consumes data from ``scc.collectors``
and ``scc.health``. The one deliberate exception is
``read_proc_stat_cpu_line()``, which reads the live CPU line from
``/proc/stat`` directly -- see its docstring for why that one accessor lives
here instead of in ``scc.collectors``.

The pure helpers (formatting, progress bars, delta/rate math) have no
dependency on an actual terminal and are unit-tested directly in
``tests/test_ui_helpers.py``. The ``Dashboard`` class is the only piece that
touches the ``curses`` module.
"""

from __future__ import annotations

import curses
import time
from typing import Any

from scc import collectors, health

REFRESH_SECONDS = 2.0
INPUT_TIMEOUT_MS = 200
SPINNER_FRAMES = ["|", "/", "-", "\\"]

STATUS_ORDER = (health.OK, health.WARN, health.ERROR, health.UNKNOWN)


# ---------------------------------------------------------------------------
# Pure formatting helpers (no curses dependency; unit-testable directly)
# ---------------------------------------------------------------------------

def format_bytes(num_bytes: float | None) -> str:
    """Format a byte count compactly (e.g. 1536 -> '1.5KiB')."""
    if num_bytes is None:
        return "n/a"
    if num_bytes < 0:
        return "n/a"

    value = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB"):
        if value < 1024.0 or unit == "PiB":
            if unit == "B":
                return f"{int(value)}{unit}"
            return f"{value:.1f}{unit}"
        value /= 1024.0
    return f"{value:.1f}PiB"


def format_rate(bytes_per_second: float | None) -> str:
    """Format a byte rate compactly (e.g. 2048 -> '2.0KiB/s')."""
    if bytes_per_second is None:
        return "n/a"
    return f"{format_bytes(bytes_per_second)}/s"


def format_percent(percent: float | None) -> str:
    if percent is None:
        return "n/a"
    return f"{percent:5.1f}%"


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "n/a"
    seconds = int(seconds)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {seconds}s"
    return f"{seconds}s"


def make_progress_bar(percent: float | None, width: int = 20) -> str:
    """Render a text progress bar. Returns an 'n/a' placeholder bar when the
    percentage is unknown, never a misleadingly empty/zero bar."""
    if width < 3:
        width = 3
    inner = width - 2
    if percent is None:
        return "[" + ("?" * inner) + "]"

    clamped = max(0.0, min(100.0, percent))
    filled = round(inner * clamped / 100.0)
    filled = max(0, min(inner, filled))
    bar = "#" * filled + "-" * (inner - filled)
    return f"[{bar}]"


def compute_rate(previous: float | None, current: float | None, elapsed_seconds: float) -> float | None:
    """Compute a per-second rate from two cumulative counter samples.

    Returns None (not a misleading zero) when there is no prior sample yet,
    the elapsed time is non-positive, or the counter appears to have reset
    (current < previous, e.g. interface reset or counter wraparound).
    """
    if previous is None or current is None:
        return None
    if elapsed_seconds <= 0:
        return None
    if current < previous:
        return None
    return (current - previous) / elapsed_seconds


def status_color_name(status: str) -> str:
    """Map a health status string to a logical color-pair name."""
    if status == health.OK:
        return "ok"
    if status == health.WARN:
        return "warn"
    if status == health.ERROR:
        return "error"
    return "unknown"


def truncate(text: str, width: int) -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= 1:
        return text[:width]
    return text[: width - 1] + "…"


# ---------------------------------------------------------------------------
# Sample store: tracks previous cumulative samples to derive live rates
# ---------------------------------------------------------------------------

class SampleStore:
    """Holds the previous sample + timestamp needed to compute deltas/rates
    (network RX/TX, CPU utilization) between successive collector calls."""

    def __init__(self) -> None:
        self.prev_time: float | None = None
        self.prev_net: dict[str, dict[str, int]] = {}
        self.prev_cpu_total: int | None = None
        self.prev_cpu_idle: int | None = None
        self.cpu_percent: float | None = None
        self.net_rates: dict[str, dict[str, float | None]] = {}

    def update(self, net_info: dict, now: float) -> None:
        elapsed = None if self.prev_time is None else now - self.prev_time

        new_prev_net: dict[str, dict[str, int]] = {}
        rates: dict[str, dict[str, float | None]] = {}
        if net_info.get("available"):
            for iface in net_info["interfaces"]:
                name = iface["interface"]
                new_prev_net[name] = {
                    "rx_bytes": iface["rx_bytes"],
                    "tx_bytes": iface["tx_bytes"],
                }
                prior = self.prev_net.get(name)
                if prior is not None and elapsed is not None:
                    rx_rate = compute_rate(prior["rx_bytes"], iface["rx_bytes"], elapsed)
                    tx_rate = compute_rate(prior["tx_bytes"], iface["tx_bytes"], elapsed)
                else:
                    rx_rate = None
                    tx_rate = None
                rates[name] = {"rx_rate": rx_rate, "tx_rate": tx_rate}

        self.prev_net = new_prev_net
        self.net_rates = rates
        self.prev_time = now

    def update_cpu(self, proc_stat_line: str | None) -> None:
        """Compute instantaneous CPU utilization from /proc/stat 'cpu' totals.

        proc_stat_line is the raw first line of /proc/stat (e.g.
        'cpu  1000 0 500 8000 ...'); this is a minimal accessor detail kept
        local to the UI layer since Task 1's collectors do not expose it.
        """
        if not proc_stat_line:
            self.cpu_percent = None
            return
        parts = proc_stat_line.split()
        if len(parts) < 5 or parts[0] != "cpu":
            self.cpu_percent = None
            return
        try:
            values = [int(p) for p in parts[1:]]
        except ValueError:
            self.cpu_percent = None
            return

        idle = values[3] + (values[4] if len(values) > 4 else 0)
        total = sum(values)

        if self.prev_cpu_total is not None and self.prev_cpu_idle is not None:
            total_delta = total - self.prev_cpu_total
            idle_delta = idle - self.prev_cpu_idle
            if total_delta > 0:
                busy_delta = total_delta - idle_delta
                self.cpu_percent = max(0.0, min(100.0, busy_delta / total_delta * 100.0))
            else:
                self.cpu_percent = None
        else:
            self.cpu_percent = None

        self.prev_cpu_total = total
        self.prev_cpu_idle = idle


def read_proc_stat_cpu_line(path: str = "/proc/stat") -> str | None:
    """Minimal read-only accessor for the aggregate CPU line in /proc/stat.

    Kept in the UI layer (rather than duplicating collector infrastructure)
    since it exists solely to feed the live CPU-utilization delta
    calculation; it performs no parsing beyond returning the raw line.
    """
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("cpu "):
                    return line
    except OSError:
        return None
    return None


# ---------------------------------------------------------------------------
# Curses dashboard
# ---------------------------------------------------------------------------

class Dashboard:
    """Owns the curses screen, layout, and the live refresh loop."""

    def __init__(self, stdscr) -> None:
        self.stdscr = stdscr
        self.samples = SampleStore()
        self.last_refresh = 0.0
        self.frame = 0
        self.running = True
        self.has_color = False
        self._setup_curses()
        self._setup_colors()

    def _setup_curses(self) -> None:
        curses.curs_set(0)
        self.stdscr.nodelay(True)
        self.stdscr.timeout(INPUT_TIMEOUT_MS)
        self.stdscr.keypad(True)

    def _setup_colors(self) -> None:
        self.has_color = curses.has_colors()
        self.pairs: dict[str, int] = {}
        if not self.has_color:
            return
        try:
            curses.start_color()
            curses.use_default_colors()
            defs = [
                ("ok", curses.COLOR_GREEN),
                ("warn", curses.COLOR_YELLOW),
                ("error", curses.COLOR_RED),
                ("unknown", curses.COLOR_CYAN),
                ("title", curses.COLOR_WHITE),
                ("dim", curses.COLOR_BLUE),
            ]
            for idx, (name, color) in enumerate(defs, start=1):
                curses.init_pair(idx, color, -1)
                self.pairs[name] = idx
        except curses.error:
            self.has_color = False
            self.pairs = {}

    def attr_for(self, name: str, bold: bool = False) -> int:
        attr = curses.A_BOLD if bold else curses.A_NORMAL
        if self.has_color and name in self.pairs:
            attr |= curses.color_pair(self.pairs[name])
        return attr

    def status_attr(self, status: str) -> int:
        return self.attr_for(status_color_name(status), bold=(status != health.OK))

    def collect(self) -> dict[str, Any]:
        now = time.time()
        hostname = collectors.get_hostname()
        os_info = collectors.get_os_kernel_info()
        uptime = collectors.get_uptime()
        cpu = collectors.get_cpu_info()
        mem = collectors.get_memory_info()
        disks = collectors.get_disk_info()
        net = collectors.get_network_info()
        battery = collectors.get_battery_info()
        thermal = collectors.get_thermal_info()
        procs = collectors.get_top_processes(limit=5)
        failed = collectors.get_failed_services()

        self.samples.update(net, now)
        self.samples.update_cpu(read_proc_stat_cpu_line())

        data = {
            "time": now,
            "hostname": hostname,
            "os": os_info,
            "uptime": uptime,
            "cpu": cpu,
            "mem": mem,
            "disks": disks,
            "net": net,
            "battery": battery,
            "thermal": thermal,
            "procs": procs,
            "failed": failed,
        }
        data["health"] = {
            "cpu": health.evaluate_cpu_load(cpu),
            "memory": health.evaluate_memory(mem),
            "disks": [health.evaluate_disk(d) for d in disks.get("disks", [])],
            "battery": health.evaluate_battery(battery),
            "failed_services": health.evaluate_failed_services(failed),
        }
        data["health"]["overall"] = self._overall_status(data["health"])
        self.last_refresh = now
        return data

    @staticmethod
    def _overall_status(health_block: dict) -> dict:
        """Roll every subsystem's status into one overall indicator.

        UNKNOWN subsystems (e.g. no battery present) never escalate the
        overall status on their own -- only WARN/ERROR do. An UNKNOWN reading
        is "no data", not a fault.
        """
        candidates = (
            [health_block["cpu"], health_block["memory"], health_block["battery"], health_block["failed_services"]]
            + health_block["disks"]
        )
        severity = {health.OK: 0, health.WARN: 1, health.ERROR: 2, health.UNKNOWN: 3}
        worst = health.OK
        for c in candidates:
            if c["status"] in (health.WARN, health.ERROR) and severity[c["status"]] > severity[worst]:
                worst = c["status"]
        return {"status": worst, "message": f"worst subsystem: {worst}"}

    def run(self) -> None:
        data = self.collect()
        while self.running:
            self.frame += 1
            self.render(data)
            key = self._get_key()
            if key == "quit":
                self.running = False
            elif key == "refresh":
                data = self.collect()
            elif key == "resize":
                curses.update_lines_cols()
            elif time.time() - self.last_refresh >= REFRESH_SECONDS:
                data = self.collect()

    def _get_key(self) -> str | None:
        try:
            ch = self.stdscr.getch()
        except curses.error:
            return None
        if ch == -1:
            return None
        if ch in (ord("q"), ord("Q")):
            return "quit"
        if ch in (ord("r"), ord("R")):
            return "refresh"
        if ch == curses.KEY_RESIZE:
            return "resize"
        return None

    # -- rendering -----------------------------------------------------

    def render(self, data: dict) -> None:
        self.stdscr.erase()
        max_y, max_x = self.stdscr.getmaxyx()

        if max_y < 3 or max_x < 20:
            self._safe_addstr(0, 0, truncate("Terminal too small", max_x))
            self.stdscr.noutrefresh()
            curses.doupdate()
            return

        row = self._draw_header(data, max_x)
        row += 1

        panels = self._build_panels(data, max_x)
        row = self._draw_panels(panels, row, max_y, max_x)

        self.stdscr.noutrefresh()
        curses.doupdate()

    def _safe_addstr(self, y: int, x: int, text: str, attr: int = curses.A_NORMAL) -> None:
        try:
            self.stdscr.addstr(y, x, text, attr)
        except curses.error:
            pass

    def _draw_header(self, data: dict, max_x: int) -> int:
        spinner = SPINNER_FRAMES[self.frame % len(SPINNER_FRAMES)]
        title = " SYSTEM COMMAND CENTER "
        self._safe_addstr(0, 0, truncate(title.center(max_x), max_x), self.attr_for("title", bold=True))

        age = time.time() - self.last_refresh
        overall = data["health"]["overall"]
        left = f"LIVE {spinner}  host: {data['hostname'].get('hostname', 'unknown')}"
        right = f"refresh age: {age:4.1f}s  [q]uit [r]efresh"
        status_text = f" overall: {overall['status']} "

        self._safe_addstr(1, 0, truncate(left, max(0, max_x - len(status_text) - 1)), self.attr_for("dim"))
        self._safe_addstr(1, max(0, max_x - len(status_text)), truncate(status_text, max_x), self.status_attr(overall["status"]))
        if max_x > len(right):
            self._safe_addstr(2, 0, truncate(right, max_x), self.attr_for("dim"))
            return 2
        return 1

    def _build_panels(self, data: dict, max_x: int) -> list[list[tuple[str, int]]]:
        """Build panels as lists of (text, attr) lines; layout decides how
        many fit given available rows."""
        panels = [
            self._panel_identity(data),
            self._panel_cpu(data),
            self._panel_memory(data),
            self._panel_disks(data, max_x),
            self._panel_network(data, max_x),
            self._panel_processes(data),
            self._panel_battery_thermal(data),
            self._panel_failed_services(data),
        ]
        return panels

    def _draw_panels(self, panels: list, start_row: int, max_y: int, max_x: int) -> int:
        row = start_row
        for panel in panels:
            if row >= max_y - 1:
                break
            for text, attr in panel:
                if row >= max_y - 1:
                    break
                self._safe_addstr(row, 0, truncate(text, max_x), attr)
                row += 1
            row += 1
        return row

    def _header_line(self, title: str) -> tuple:
        return (f"-- {title} " + "-" * max(0, 40 - len(title)), self.attr_for("title", bold=True))

    def _panel_identity(self, data: dict) -> list:
        lines = [self._header_line("MACHINE")]
        hostname = data["hostname"].get("hostname", "unknown")
        os_info = data["os"]
        if os_info.get("available"):
            distro = os_info.get("distro_name") or "unknown distro"
            release = os_info.get("release", "unknown kernel")
            lines.append((f"  host: {hostname}   os: {distro}   kernel: {release}", curses.A_NORMAL))
        else:
            lines.append((f"  host: {hostname}   os: unavailable", curses.A_NORMAL))

        uptime = data["uptime"]
        if uptime.get("available"):
            lines.append((f"  uptime: {format_duration(uptime['uptime_seconds'])}", curses.A_NORMAL))
        else:
            lines.append(("  uptime: n/a", curses.A_NORMAL))
        return lines

    def _panel_cpu(self, data: dict) -> list:
        lines = [self._header_line("CPU / LOAD")]
        cpu = data["cpu"]
        cpu_health = data["health"]["cpu"]
        model = cpu.get("model_name") or "unknown model"
        count = cpu.get("logical_count") or "?"
        live_pct = self.samples.cpu_percent
        bar = make_progress_bar(live_pct)
        pct_text = format_percent(live_pct)
        lines.append((f"  {model} ({count} logical)", curses.A_NORMAL))
        lines.append((f"  util: {bar} {pct_text}", self.status_attr(cpu_health["status"])))
        load = cpu.get("load_average")
        if load:
            lines.append((
                f"  load avg: {load['1min']:.2f} {load['5min']:.2f} {load['15min']:.2f}  [{cpu_health['status']}]",
                self.status_attr(cpu_health["status"]),
            ))
        else:
            lines.append(("  load avg: n/a", curses.A_NORMAL))
        return lines

    def _panel_memory(self, data: dict) -> list:
        lines = [self._header_line("MEMORY / SWAP")]
        mem = data["mem"]
        mem_health = data["health"]["memory"]
        if mem.get("available"):
            bar = make_progress_bar(mem["percent_used"])
            lines.append((
                f"  mem:  {bar} {format_percent(mem['percent_used'])}  "
                f"{format_bytes((mem['used_kb'] or 0) * 1024)}/{format_bytes((mem['total_kb'] or 0) * 1024)}",
                self.status_attr(mem_health["status"]),
            ))
            if mem.get("swap_total_kb"):
                swap_bar = make_progress_bar(mem["swap_percent_used"])
                lines.append((
                    f"  swap: {swap_bar} {format_percent(mem['swap_percent_used'])}",
                    curses.A_NORMAL,
                ))
            else:
                lines.append(("  swap: n/a", curses.A_NORMAL))
        else:
            lines.append(("  memory: unavailable", curses.A_NORMAL))
        return lines

    def _panel_disks(self, data: dict, max_x: int) -> list:
        lines = [self._header_line("DISKS")]
        disks = data["disks"]
        if not disks.get("available"):
            lines.append((f"  disks: unavailable ({disks.get('reason')})", curses.A_NORMAL))
            return lines
        for disk, disk_health in zip(disks["disks"][:4], data["health"]["disks"]):
            bar = make_progress_bar(disk.get("percent_used"), width=14)
            mount = truncate(disk["mountpoint"], max(1, max_x - 40))
            lines.append((
                f"  {mount:<20} {bar} {format_percent(disk.get('percent_used'))}",
                self.status_attr(disk_health["status"]),
            ))
        return lines

    def _panel_network(self, data: dict, max_x: int) -> list:
        lines = [self._header_line("NETWORK")]
        net = data["net"]
        if not net.get("available"):
            lines.append((f"  network: unavailable ({net.get('reason')})", curses.A_NORMAL))
            return lines
        shown = 0
        for iface in net["interfaces"]:
            if iface.get("is_loopback"):
                continue
            name = iface["interface"]
            rates = self.samples.net_rates.get(name, {})
            rx = format_rate(rates.get("rx_rate"))
            tx = format_rate(rates.get("tx_rate"))
            lines.append((f"  {truncate(name, 10):<10} rx: {rx:>12}  tx: {tx:>12}", curses.A_NORMAL))
            shown += 1
            if shown >= 4:
                break
        if shown == 0:
            lines.append(("  no non-loopback interfaces", curses.A_NORMAL))
        return lines

    def _panel_processes(self, data: dict) -> list:
        lines = [self._header_line("TOP PROCESSES (by memory)")]
        procs = data["procs"]
        if not procs.get("available"):
            lines.append((f"  processes: unavailable ({procs.get('reason')})", curses.A_NORMAL))
            return lines
        by_mem = procs.get("by_memory") or []
        if not by_mem:
            lines.append(("  no process data", curses.A_NORMAL))
        for p in by_mem[:4]:
            rss = format_bytes((p.get("rss_kb") or 0) * 1024) if p.get("rss_kb") is not None else "n/a"
            lines.append((f"  {p['pid']:>6}  {truncate(p['name'], 20):<20}  rss: {rss}", curses.A_NORMAL))
        return lines

    def _panel_battery_thermal(self, data: dict) -> list:
        lines = [self._header_line("BATTERY / THERMAL")]
        battery = data["battery"]
        battery_health = data["health"]["battery"]
        if battery.get("available"):
            for b in battery["batteries"][:2]:
                bar = make_progress_bar(b.get("capacity_percent"), width=14)
                status_text = b.get("status") or "unknown"
                lines.append((
                    f"  {b['name']}: {bar} {format_percent(b.get('capacity_percent'))} ({status_text})",
                    self.status_attr(battery_health["status"]),
                ))
        else:
            lines.append(("  battery: n/a", curses.A_NORMAL))

        thermal = data["thermal"]
        if thermal.get("available"):
            zone_texts = []
            for z in thermal["zones"][:3]:
                label = z.get("label") or z["zone"]
                temp = z.get("temp_celsius")
                temp_text = f"{temp:.1f}C" if temp is not None else "n/a"
                zone_texts.append(f"{label}={temp_text}")
            lines.append(("  temps: " + "  ".join(zone_texts), curses.A_NORMAL))
        else:
            lines.append(("  temps: n/a", curses.A_NORMAL))
        return lines

    def _panel_failed_services(self, data: dict) -> list:
        lines = [self._header_line("FAILED SERVICES")]
        failed = data["failed"]
        failed_health = data["health"]["failed_services"]
        if not failed.get("available"):
            lines.append((f"  failed services: unavailable ({failed.get('reason')})", curses.A_NORMAL))
            return lines
        count = failed["failed_count"]
        if count == 0:
            lines.append(("  no failed units", self.status_attr(failed_health["status"])))
        else:
            attr = self.status_attr(failed_health["status"])
            lines.append((f"  {count} failed unit(s)", attr))
            for svc in failed["services"][:3]:
                lines.append((f"    {svc.get('unit', '?')}", attr))
        return lines


def run_dashboard(stdscr) -> None:
    dashboard = Dashboard(stdscr)
    dashboard.run()
