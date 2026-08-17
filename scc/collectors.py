"""Read-only Linux system data collectors.

Every public ``get_*`` function returns a plain dict (or a dict containing
lists of dicts) and is designed to never raise: missing files, permission
errors, absent commands, and malformed data all result in an explicit
``{"available": False, "reason": ...}`` marker instead of an exception.

Data sources are limited to /proc, /sys, and the Python standard library
(``platform``, ``os``, ``shutil``, ``socket``, ``subprocess``). Where an
external command is used as a fallback (e.g. ``ps``), it is always invoked
via ``subprocess.run`` with an explicit argument list, a timeout, and
tolerant handling of a missing binary or non-zero exit status. Nothing here
writes to the filesystem or mutates system state.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
from typing import Any

PROC_UPTIME = "/proc/uptime"
PROC_LOADAVG = "/proc/loadavg"
PROC_CPUINFO = "/proc/cpuinfo"
PROC_MEMINFO = "/proc/meminfo"
PROC_MOUNTS = "/proc/mounts"
PROC_NET_DEV = "/proc/net/dev"
PROC_DIR = "/proc"
PROC_HOSTNAME = "/proc/sys/kernel/hostname"
ETC_OS_RELEASE = "/etc/os-release"
SYS_POWER_SUPPLY = "/sys/class/power_supply"
SYS_THERMAL = "/sys/class/thermal"

# Filesystem types that do not represent real, user-relevant storage and are
# excluded from disk usage reporting.
PSEUDO_FS_TYPES = {
    "proc", "sysfs", "devtmpfs", "tmpfs", "devpts", "cgroup", "cgroup2",
    "pstore", "bpf", "tracefs", "debugfs", "securityfs", "autofs",
    "mqueue", "hugetlbfs", "fusectl", "configfs", "binfmt_misc",
    "rpc_pipefs", "sunrpc", "efivarfs", "nsfs",
}

SUBPROCESS_TIMEOUT = 3.0
# Upper bound on decoded stdout kept from a subprocess call. Real ps/systemctl
# output on this dashboard's scale is at most a few KB; this is a defensive
# cap against a misbehaving/hostile binary returning unbounded output.
SUBPROCESS_MAX_OUTPUT_CHARS = 262_144


def _unavailable(reason: str) -> dict:
    return {"available": False, "reason": reason}


def _read_text(path: str) -> str | None:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return None


def _run_command(args: list[str], timeout: float = SUBPROCESS_TIMEOUT):
    """Run a read-only command safely. Returns (stdout, error_reason)."""
    try:
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return None, f"command not found: {args[0]}"
    except subprocess.TimeoutExpired:
        return None, f"command timed out: {' '.join(args)}"
    except OSError as exc:
        return None, f"command failed: {exc}"

    if result.returncode != 0 and not result.stdout:
        return None, f"command exited {result.returncode}"
    return result.stdout[:SUBPROCESS_MAX_OUTPUT_CHARS], None


# ---------------------------------------------------------------------------
# Hostname
# ---------------------------------------------------------------------------

def get_hostname(path: str = PROC_HOSTNAME) -> dict:
    try:
        name = socket.gethostname()
        if name:
            return {"available": True, "hostname": name}
    except OSError:
        pass

    text = _read_text(path)
    if text:
        name = text.strip()
        if name:
            return {"available": True, "hostname": name}

    return _unavailable("hostname not determinable")


# ---------------------------------------------------------------------------
# Distro / kernel info
# ---------------------------------------------------------------------------

def _parse_os_release(text: str) -> dict:
    info = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        info[key.strip()] = value
    return info


def get_os_kernel_info(os_release_path: str = ETC_OS_RELEASE) -> dict:
    result: dict[str, Any] = {"available": True}

    try:
        uname = platform.uname()
    except Exception:
        uname = None

    if uname:
        result["system"] = uname.system
        result["node"] = uname.node
        result["release"] = uname.release
        result["version"] = uname.version
        result["machine"] = uname.machine
    else:
        result["available"] = False
        result["reason"] = "platform.uname() failed"

    text = _read_text(os_release_path)
    if text:
        distro = _parse_os_release(text)
        result["distro_name"] = distro.get("PRETTY_NAME") or distro.get("NAME")
        result["distro_version"] = distro.get("VERSION")
    else:
        result["distro_name"] = None
        result["distro_version"] = None
        result["distro_reason"] = f"{os_release_path} not readable"

    return result


# ---------------------------------------------------------------------------
# Uptime
# ---------------------------------------------------------------------------

def _parse_uptime(text: str) -> tuple[float, float]:
    parts = text.split()
    return float(parts[0]), float(parts[1])


def get_uptime(path: str = PROC_UPTIME) -> dict:
    text = _read_text(path)
    if not text:
        return _unavailable(f"{path} not readable")
    try:
        uptime_seconds, idle_seconds = _parse_uptime(text)
    except (ValueError, IndexError):
        return _unavailable("malformed uptime data")
    return {
        "available": True,
        "uptime_seconds": uptime_seconds,
        "idle_seconds": idle_seconds,
    }


# ---------------------------------------------------------------------------
# CPU model / core counts / load average
# ---------------------------------------------------------------------------

def _parse_cpuinfo(text: str) -> dict:
    model_name = None
    logical_count = 0
    core_ids: set[tuple[str, str]] = set()
    physical_id = None

    for line in text.splitlines():
        if not line.strip():
            physical_id = None
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if key == "processor":
            logical_count += 1
        elif key == "model name" and model_name is None:
            model_name = value
        elif key == "physical id":
            physical_id = value
        elif key == "core id" and physical_id is not None:
            core_ids.add((physical_id, value))

    return {
        "model_name": model_name,
        "logical_count": logical_count,
        "physical_core_count": len(core_ids) or None,
    }


def _parse_loadavg(text: str) -> tuple[float, float, float]:
    parts = text.split()
    return float(parts[0]), float(parts[1]), float(parts[2])


def get_cpu_info(cpuinfo_path: str = PROC_CPUINFO, loadavg_path: str = PROC_LOADAVG) -> dict:
    result: dict[str, Any] = {"available": True}

    text = _read_text(cpuinfo_path)
    parsed = None
    if text:
        try:
            parsed = _parse_cpuinfo(text)
        except Exception:
            parsed = None

    if parsed:
        result["model_name"] = parsed["model_name"]
        result["logical_count"] = parsed["logical_count"] or os.cpu_count()
        result["physical_core_count"] = parsed["physical_core_count"]
    else:
        result["model_name"] = None
        result["logical_count"] = os.cpu_count()
        result["physical_core_count"] = None

    load_text = _read_text(loadavg_path)
    if load_text:
        try:
            load1, load5, load15 = _parse_loadavg(load_text)
            result["load_average"] = {"1min": load1, "5min": load5, "15min": load15}
        except (ValueError, IndexError):
            result["load_average"] = None
            result["load_average_reason"] = "malformed loadavg data"
    else:
        try:
            load1, load5, load15 = os.getloadavg()
            result["load_average"] = {"1min": load1, "5min": load5, "15min": load15}
        except OSError:
            result["load_average"] = None
            result["load_average_reason"] = f"{loadavg_path} not readable"

    if result["model_name"] is None and not result["logical_count"]:
        result["available"] = False
        result["reason"] = "no cpu data available"

    return result


# ---------------------------------------------------------------------------
# RAM / swap
# ---------------------------------------------------------------------------

def _parse_meminfo(text: str) -> dict:
    values: dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, rest = line.partition(":")
        parts = rest.strip().split()
        if not parts:
            continue
        try:
            values[key.strip()] = int(parts[0])
        except ValueError:
            continue
    return values


def get_memory_info(path: str = PROC_MEMINFO) -> dict:
    text = _read_text(path)
    if not text:
        return _unavailable(f"{path} not readable")

    values = _parse_meminfo(text)
    total = values.get("MemTotal")
    if total is None:
        return _unavailable("MemTotal missing from meminfo")

    free = values.get("MemFree")
    available = values.get("MemAvailable")
    buffers = values.get("Buffers", 0)
    cached = values.get("Cached", 0)
    swap_total = values.get("SwapTotal")
    swap_free = values.get("SwapFree")

    effective_available = available if available is not None else (free or 0) + buffers + cached
    used = max(total - effective_available, 0)
    percent_used = (used / total * 100) if total else None

    result = {
        "available": True,
        "total_kb": total,
        "free_kb": free,
        "available_kb": effective_available,
        "used_kb": used,
        "percent_used": percent_used,
        "swap_total_kb": None,
        "swap_free_kb": None,
        "swap_used_kb": None,
        "swap_percent_used": None,
    }

    if swap_total is not None:
        swap_used = swap_total - (swap_free or 0)
        result["swap_total_kb"] = swap_total
        result["swap_free_kb"] = swap_free
        result["swap_used_kb"] = swap_used
        result["swap_percent_used"] = (swap_used / swap_total * 100) if swap_total else None

    return result


# ---------------------------------------------------------------------------
# Mounted disks / filesystems
# ---------------------------------------------------------------------------

def _parse_mounts(text: str) -> list[dict]:
    entries = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        device, mountpoint, fstype = parts[0], parts[1], parts[2]
        mountpoint = mountpoint.replace("\\040", " ")
        entries.append({"device": device, "mountpoint": mountpoint, "fstype": fstype})
    return entries


def get_disk_info(mounts_path: str = PROC_MOUNTS) -> dict:
    text = _read_text(mounts_path)
    if not text:
        return _unavailable(f"{mounts_path} not readable")

    entries = _parse_mounts(text)
    seen_mountpoints: set[str] = set()
    disks = []
    for entry in entries:
        fstype = entry["fstype"]
        mountpoint = entry["mountpoint"]
        if fstype in PSEUDO_FS_TYPES or mountpoint in seen_mountpoints:
            continue
        seen_mountpoints.add(mountpoint)

        disk: dict[str, Any] = {
            "device": entry["device"],
            "mountpoint": mountpoint,
            "fstype": fstype,
        }
        try:
            usage = shutil.disk_usage(mountpoint)
            disk["available"] = True
            disk["total_bytes"] = usage.total
            disk["used_bytes"] = usage.used
            disk["free_bytes"] = usage.free
            disk["percent_used"] = (usage.used / usage.total * 100) if usage.total else None
        except OSError as exc:
            disk["available"] = False
            disk["reason"] = str(exc)
        disks.append(disk)

    if not disks:
        return {"available": False, "reason": "no real filesystems found", "disks": []}
    return {"available": True, "disks": disks}


# ---------------------------------------------------------------------------
# Network interfaces / cumulative RX-TX counters
# ---------------------------------------------------------------------------

def _parse_net_dev(text: str) -> list[dict]:
    interfaces = []
    for line in text.splitlines():
        if ":" not in line:
            continue
        name, _, rest = line.partition(":")
        name = name.strip()
        fields = rest.split()
        if not name or len(fields) < 16:
            continue
        try:
            rx_bytes, rx_packets, rx_errors = int(fields[0]), int(fields[1]), int(fields[2])
            tx_bytes, tx_packets, tx_errors = int(fields[8]), int(fields[9]), int(fields[10])
        except ValueError:
            continue
        interfaces.append({
            "interface": name,
            "is_loopback": name == "lo",
            "rx_bytes": rx_bytes,
            "rx_packets": rx_packets,
            "rx_errors": rx_errors,
            "tx_bytes": tx_bytes,
            "tx_packets": tx_packets,
            "tx_errors": tx_errors,
        })
    return interfaces


def get_network_info(path: str = PROC_NET_DEV) -> dict:
    text = _read_text(path)
    if not text:
        return _unavailable(f"{path} not readable")

    interfaces = _parse_net_dev(text)
    if not interfaces:
        return _unavailable("no network interfaces parsed")
    return {"available": True, "interfaces": interfaces}


# ---------------------------------------------------------------------------
# Battery
# ---------------------------------------------------------------------------

def get_battery_info(power_supply_dir: str = SYS_POWER_SUPPLY) -> dict:
    try:
        entries = os.listdir(power_supply_dir)
    except OSError:
        return _unavailable(f"{power_supply_dir} not available")

    batteries = []
    for name in sorted(entries):
        base = os.path.join(power_supply_dir, name)
        type_text = _read_text(os.path.join(base, "type"))
        if not type_text or type_text.strip() != "Battery":
            continue

        capacity_text = _read_text(os.path.join(base, "capacity"))
        status_text = _read_text(os.path.join(base, "status"))

        capacity_percent = None
        if capacity_text:
            try:
                capacity_percent = int(capacity_text.strip())
            except ValueError:
                capacity_percent = None

        batteries.append({
            "name": name,
            "capacity_percent": capacity_percent,
            "status": status_text.strip() if status_text else None,
        })

    if not batteries:
        return {"available": False, "reason": "no battery present", "batteries": []}
    return {"available": True, "batteries": batteries}


# ---------------------------------------------------------------------------
# Thermal
# ---------------------------------------------------------------------------

def get_thermal_info(thermal_dir: str = SYS_THERMAL) -> dict:
    try:
        entries = os.listdir(thermal_dir)
    except OSError:
        return _unavailable(f"{thermal_dir} not available")

    zones = []
    for name in sorted(entries):
        if not name.startswith("thermal_zone"):
            continue
        base = os.path.join(thermal_dir, name)
        type_text = _read_text(os.path.join(base, "type"))
        temp_text = _read_text(os.path.join(base, "temp"))

        temp_celsius = None
        if temp_text:
            try:
                temp_celsius = int(temp_text.strip()) / 1000
            except ValueError:
                temp_celsius = None

        zones.append({
            "zone": name,
            "label": type_text.strip() if type_text else None,
            "temp_celsius": temp_celsius,
        })

    if not zones:
        return {"available": False, "reason": "no thermal zones found", "zones": []}
    return {"available": True, "zones": zones}


# ---------------------------------------------------------------------------
# Top CPU / RAM processes
# ---------------------------------------------------------------------------

def _parse_proc_stat(text: str):
    """Parse /proc/<pid>/stat content -> (comm, utime, stime) or None.

    The command name is delimited by the first '(' and the last ')' since it
    may itself contain spaces or parentheses.
    """
    open_paren = text.find("(")
    close_paren = text.rfind(")")
    if open_paren == -1 or close_paren == -1 or close_paren < open_paren:
        return None

    comm = text[open_paren + 1:close_paren]
    rest = text[close_paren + 2:].split()
    # Fields after comm (0-indexed): state=0 ... utime=11 stime=12
    if len(rest) < 13:
        return None
    try:
        utime = int(rest[11])
        stime = int(rest[12])
    except (ValueError, IndexError):
        return None
    return comm, utime, stime


def _parse_proc_status_rss(text: str):
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    return int(parts[1])
                except ValueError:
                    return None
    return None


def _fallback_top_processes_via_ps(limit: int) -> dict:
    stdout, error = _run_command(
        ["ps", "-eo", "pid,comm,time,rss", "--sort=-rss", "--no-headers"]
    )
    if stdout is None:
        return _unavailable(f"process listing unavailable: {error}")

    by_mem = []
    for line in stdout.splitlines()[:limit]:
        parts = line.split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            rss_kb = int(parts[3])
        except ValueError:
            continue
        by_mem.append({"pid": pid, "name": parts[1], "cpu_time": parts[2], "rss_kb": rss_kb})

    if not by_mem:
        return _unavailable("no process data parsed from ps")

    return {"available": True, "source": "ps", "by_cpu_time": [], "by_memory": by_mem}


def get_top_processes(limit: int = 5, proc_dir: str = PROC_DIR) -> dict:
    try:
        pid_entries = [p for p in os.listdir(proc_dir) if p.isdigit()]
    except OSError:
        return _fallback_top_processes_via_ps(limit)

    processes = []
    for pid in pid_entries:
        stat_text = _read_text(os.path.join(proc_dir, pid, "stat"))
        if not stat_text:
            continue
        parsed = _parse_proc_stat(stat_text)
        if not parsed:
            continue
        comm, utime, stime = parsed

        status_text = _read_text(os.path.join(proc_dir, pid, "status"))
        rss_kb = _parse_proc_status_rss(status_text) if status_text else None

        processes.append({
            "pid": int(pid),
            "name": comm,
            "cpu_time_ticks": utime + stime,
            "rss_kb": rss_kb,
        })

    if not processes:
        return _fallback_top_processes_via_ps(limit)

    by_cpu = sorted(processes, key=lambda p: p["cpu_time_ticks"], reverse=True)[:limit]
    by_mem = sorted(
        (p for p in processes if p["rss_kb"] is not None),
        key=lambda p: p["rss_kb"],
        reverse=True,
    )[:limit]

    return {
        "available": True,
        "source": "proc",
        "by_cpu_time": by_cpu,
        "by_memory": by_mem,
    }


# ---------------------------------------------------------------------------
# Failed systemd services
# ---------------------------------------------------------------------------

def get_failed_services() -> dict:
    if shutil.which("systemctl") is None:
        return _unavailable("systemctl not found")

    stdout, error = _run_command(
        ["systemctl", "--failed", "--no-legend", "--plain", "--no-pager"]
    )
    if stdout is None:
        return _unavailable(f"systemctl query failed: {error}")

    services = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 4)
        entry = {"unit": parts[0]}
        if len(parts) > 1:
            entry["load"] = parts[1]
        if len(parts) > 2:
            entry["active"] = parts[2]
        if len(parts) > 3:
            entry["sub"] = parts[3]
        if len(parts) > 4:
            entry["description"] = parts[4]
        services.append(entry)

    return {"available": True, "failed_count": len(services), "services": services}
