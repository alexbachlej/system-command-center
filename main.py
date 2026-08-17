"""Entrypoint for System Command Center.

This module only owns process entry, argument parsing, and the curses
wrapper/teardown boundary. Rendering and layout live in scc/ui.py; data
acquisition lives in scc/collectors.py and scc/health.py.
"""

from __future__ import annotations

import argparse
import curses
import sys

from scc import ui


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="scc",
        description="System Command Center: a local, read-only live terminal dashboard.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    parse_args(argv)
    try:
        curses.wrapper(ui.run_dashboard)
    except KeyboardInterrupt:
        return 0
    except curses.error as exc:
        # curses.wrapper() has already restored the terminal by the time any
        # exception reaches here, so it is safe to print directly.
        print(f"scc: terminal error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - top-level safety net
        print(f"scc: unexpected error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
