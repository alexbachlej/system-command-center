# System Command Center

[![CI](https://github.com/alexbachlej/system-command-center/actions/workflows/ci.yml/badge.svg)](https://github.com/alexbachlej/system-command-center/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Zero dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen.svg)](requirements.txt)

A local, **read-only** terminal dashboard for Linux system status. One
command, no install, no config, no network calls, no telemetry, no
dependencies beyond the Python 3 standard library.

```
                          SYSTEM COMMAND CENTER
LIVE |  host: box01                          refresh age: 0.4s  [q]uit [r]efresh
                                                                   overall: OK

-- MACHINE -----------------------------------
  host: box01   os: Ubuntu 22.04 LTS   kernel: 6.5.0-generic
  uptime: 4d 11h 22m

-- CPU / LOAD ----------------------------------
  Intel(R) Core(TM) i5-4340M CPU @ 2.90GHz (4 logical)
  util: [######--------------]  32.1%
  load avg: 0.42 0.31 0.28  [OK]

-- MEMORY / SWAP -------------------------------
  mem:  [###---------------]  13.9%  1.1GiB/7.7GiB
  swap: [------------------]   0.0%

-- DISKS ---------------------------------------
  /                    [###----------]  23.7%
  /boot/efi            [-------------]   1.2%

-- NETWORK --------------------------------------
  wlp2s0     rx:      271B/s  tx:      714B/s

-- TOP PROCESSES (by memory) --------------------
   1397  cinnamon              rss: 186.4MiB
    975  Xorg                  rss: 97.7MiB

-- BATTERY / THERMAL -----------------------------
  battery: n/a
  temps: acpitz=14.0C  x86_pkg_temp=63.0C

-- FAILED SERVICES --------------------------------
  no failed units
```

## Why

Most system dashboards either want you to install a daemon, expose a web
port, ship metrics somewhere, or run as root. This one doesn't do any of
that. It reads `/proc` and `/sys`, formats what it finds, and exits cleanly.
That's it.

- **Read-only, always.** No collector, ever, writes to the filesystem,
  `/proc`, or `/sys`. No root/sudo required.
- **Zero dependencies.** Python 3 standard library only — `curses`, `os`,
  `platform`, `shutil`, `socket`, `subprocess`. Nothing to `pip install`,
  nothing that can go stale in a lockfile.
- **Degrades honestly.** No battery on this box? No thermal zones? No
  `systemctl`? You get an explicit `n/a`, never a fabricated zero or a
  crash. See [Data sources and fallback behavior](#data-sources-and-fallback-behavior).
- **Live rates, not raw counters.** Network throughput and CPU utilization
  are computed from deltas between samples, not misread as instantaneous
  values from cumulative kernel counters.

## Quick start

```bash
git clone https://github.com/alexbachlej/system-command-center.git
cd system-command-center
./run.sh
```

or directly:

```bash
python3 main.py
```

Both launch the live full-screen dashboard in the current terminal.

### Keyboard controls

| Key     | Action                                  |
|---------|------------------------------------------|
| `q`     | Quit and restore the terminal             |
| `r`     | Force an immediate refresh                |
| (any)   | The display also refreshes automatically every ~2 seconds |

The dashboard reacts to terminal resize (including small terminals, where
panels are trimmed rather than crashing), restores the terminal on `q`,
Ctrl-C, or any unhandled error, and requires a real terminal to run
interactively (a non-interactive/no-TTY invocation exits with a short error
message instead of corrupting the shell).

## Requirements

- Python **3.10+**, standard library only — no `pip install` needed.
- **Linux** (reads `/proc`, `/sys`, and optionally `/etc/os-release`).
- No root/sudo required. Nothing is written to the filesystem, `/proc`, or
  `/sys`; every collector is read-only.

## Installation options

You don't need to install anything — `./run.sh` / `python3 main.py` work
straight from a clone. If you'd rather have a `scc` command on your `PATH`:

```bash
pip install .
scc
```

## Panels

Machine identity, CPU/load, memory/swap, disks, network RX/TX, top
processes (by memory), battery/temperatures (when available), failed
systemd services, and an overall health rollup (`OK` / `WARN` / `ERROR` /
`UNKNOWN`) that reflects the worst subsystem across CPU, memory, disks,
battery, and failed services.

## Data sources and fallback behavior

| Metric | Primary source | Fallback / notes |
|---|---|---|
| Hostname | `socket.gethostname()` | `/proc/sys/kernel/hostname` |
| OS / kernel | `platform.uname()` | distro name/version from `/etc/os-release` if present, otherwise reported unavailable |
| Uptime | `/proc/uptime` | none; marked unavailable if unreadable |
| CPU model/cores/load | `/proc/cpuinfo`, `/proc/loadavg` | `os.cpu_count()` / `os.getloadavg()` if the proc files are missing |
| Memory/swap | `/proc/meminfo` | none; marked unavailable if `MemTotal` can't be parsed |
| Disks | `/proc/mounts` + `shutil.disk_usage()` | pseudo filesystems (proc, sysfs, tmpfs, cgroup, etc.) are skipped; a mount that fails `disk_usage` is reported per-entry as unavailable |
| Network interfaces | `/proc/net/dev` | cumulative counters; the dashboard derives live RX/TX rates from deltas between samples |
| Battery | `/sys/class/power_supply/*` | reported unavailable (not an error) on desktops/servers with no battery |
| Thermal | `/sys/class/thermal/thermal_zone*` | reported unavailable if no thermal zones exist |
| Top processes | `/proc/<pid>/stat` + `/proc/<pid>/status` | falls back to `ps -eo pid,comm,time,rss --sort=-rss` if `/proc` can't be listed; exposes cumulative CPU ticks, not instantaneous percentage |
| Failed systemd services | `systemctl --failed` | reported unavailable if `systemctl` is not on `PATH` |

All subprocess calls (`ps`, `systemctl`) use an explicit argument list (never
`shell=True`), a timeout, a cap on decoded output size, and tolerate a
missing binary or non-zero exit.

## Health thresholds

`scc/health.py` maps collector output to a status using conservative,
documented thresholds — see that module's docstrings for the exact
rationale behind each cutoff (e.g. CPU load ratio, memory/disk percent
used, battery capacity while discharging, any failed systemd unit). The
thresholds favor `WARN`/`ERROR` over a false `OK`: this is an
operator-facing indicator, not a tuned alerting system, so it deliberately
errs toward flagging.

## Project layout

- `scc/collectors.py` — one function per data source. Every function
  returns a plain dict/list and never raises; missing or malformed data
  yields an explicit `{"available": False, "reason": "..."}` marker instead.
- `scc/health.py` — maps collector output to `OK` / `WARN` / `ERROR` /
  `UNKNOWN`. Purely evaluates data already collected; does not touch the
  system.
- `scc/ui.py` — the curses dashboard. Owns layout/panels/formatting/color
  and the live refresh loop; holds the previous sample (network counters,
  CPU ticks) needed to compute live rates. The formatting/progress-bar/rate
  helpers have no curses dependency and are unit-tested directly.
- `main.py` — entrypoint only: argument parsing and the `curses.wrapper`
  try/finally boundary that guarantees terminal restoration on exit.
- `run.sh` — launcher that runs `main.py` from the project root and exits
  with the program's status code.
- `tests/` — unit tests for the collector parsers, health thresholds, and
  UI formatting helpers, all runnable without a terminal or privileged host
  state.

## Testing

```bash
python3 -m unittest discover -s tests -v
```

The suite covers: collector parsing against synthetic `/proc`-style
fixtures, graceful degradation when a file/command is missing, every
`scc.health` threshold (including exact boundary values), and the pure
`scc.ui` formatting/rate helpers. A dedicated regression test statically
verifies every `curses.*` attribute referenced anywhere in the codebase
actually exists on the real `curses` module, catching API typos without
needing a live terminal.

## Contributing

Issues and pull requests are welcome. If you're proposing a new data
source or panel, keep the existing contract: collectors never raise and
always degrade to an explicit unavailable marker, and nothing writes to
the host system.

## License

[MIT](LICENSE) © 2026 Alex Bachlej
