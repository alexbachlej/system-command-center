"""Conservative, read-only health evaluation over collector output.

This layer only maps already-collected data to a status; it never reads or
writes system state itself. Thresholds are deliberately cautious (favor
WARN/ERROR over a false OK) since this is an operator-facing status
indicator, not a tuned monitoring/alerting system. Each threshold's rationale
is documented on its evaluate_* function.
"""

from __future__ import annotations

OK = "OK"
WARN = "WARN"
ERROR = "ERROR"
UNKNOWN = "UNKNOWN"

_SEVERITY = {OK: 0, WARN: 1, ERROR: 2, UNKNOWN: 3}


def _status(status: str, message: str) -> dict:
    return {"status": status, "message": message}


def evaluate_cpu_load(cpu_info: dict) -> dict:
    """Evaluate 1-minute load average relative to logical CPU count.

    Thresholds (load / cpu_count):
      < 0.7  -> OK     (headroom for bursts)
      < 1.0  -> WARN   (approaching full utilization)
      >= 1.0 -> ERROR  (load exceeds available cores, work is queueing)
    """
    if not cpu_info or not cpu_info.get("available"):
        return _status(UNKNOWN, "cpu info unavailable")

    load = cpu_info.get("load_average")
    cpu_count = cpu_info.get("logical_count")
    if not load or not cpu_count:
        return _status(UNKNOWN, "load average or cpu count unavailable")

    ratio = load["1min"] / cpu_count
    message = f"load {load['1min']:.2f} across {cpu_count} cpu(s)"
    if ratio < 0.7:
        return _status(OK, message)
    if ratio < 1.0:
        return _status(WARN, message)
    return _status(ERROR, message)


def evaluate_memory(memory_info: dict) -> dict:
    """Evaluate memory pressure from percent used.

    Thresholds:
      < 75%  -> OK
      < 90%  -> WARN
      >= 90% -> ERROR
    """
    if not memory_info or not memory_info.get("available"):
        return _status(UNKNOWN, "memory info unavailable")

    percent = memory_info.get("percent_used")
    if percent is None:
        return _status(UNKNOWN, "memory percentage not computable")

    message = f"{percent:.1f}% used"
    if percent < 75:
        return _status(OK, message)
    if percent < 90:
        return _status(WARN, message)
    return _status(ERROR, message)


def evaluate_disk(disk_entry: dict) -> dict:
    """Evaluate a single mount entry from get_disk_info()["disks"].

    Thresholds:
      < 80%  -> OK
      < 95%  -> WARN
      >= 95% -> ERROR  (near-full filesystems risk write failures)
    """
    if not disk_entry or not disk_entry.get("available"):
        return _status(UNKNOWN, "disk usage unavailable")

    percent = disk_entry.get("percent_used")
    if percent is None:
        return _status(UNKNOWN, "disk percentage not computable")

    message = f"{percent:.1f}% used"
    if percent < 80:
        return _status(OK, message)
    if percent < 95:
        return _status(WARN, message)
    return _status(ERROR, message)


def evaluate_battery(battery_info: dict) -> dict:
    """Evaluate battery state, if a battery is present.

    Thresholds apply only while discharging (charging/full is always OK):
      < 10%  -> ERROR
      < 20%  -> WARN
      else   -> OK

    Returns UNKNOWN when no battery is present or capacity cannot be read;
    this is a desktop-safe default, not a fault.
    """
    if not battery_info or not battery_info.get("available"):
        return _status(UNKNOWN, "no battery present or battery info unavailable")

    batteries = battery_info.get("batteries") or []
    if not batteries:
        return _status(UNKNOWN, "no battery entries reported")

    worst = _status(OK, "battery nominal")
    for battery in batteries:
        name = battery.get("name")
        capacity = battery.get("capacity_percent")
        status_text = (battery.get("status") or "").lower()

        if capacity is None:
            candidate = _status(UNKNOWN, f"{name}: capacity unavailable")
        elif status_text == "discharging" and capacity < 10:
            candidate = _status(ERROR, f"{name}: {capacity}% discharging")
        elif status_text == "discharging" and capacity < 20:
            candidate = _status(WARN, f"{name}: {capacity}% discharging")
        else:
            candidate = _status(OK, f"{name}: {capacity}% {status_text or 'unknown state'}")

        if _SEVERITY[candidate["status"]] > _SEVERITY[worst["status"]]:
            worst = candidate

    return worst


def evaluate_failed_services(failed_services_info: dict) -> dict:
    """Evaluate the failed-systemd-units report.

    Any failed unit is treated as ERROR (not WARN): a failed systemd service
    is an operator-actionable fault, not a soft warning. UNKNOWN is used when
    ``systemctl`` isn't available rather than presented as a false OK.
    """
    if not failed_services_info or not failed_services_info.get("available"):
        return _status(UNKNOWN, "failed services info unavailable")

    count = failed_services_info.get("failed_count", 0)
    if count == 0:
        return _status(OK, "no failed units")
    return _status(ERROR, f"{count} failed unit(s)")
