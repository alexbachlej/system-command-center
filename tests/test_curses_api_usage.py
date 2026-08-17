"""Regression test: every curses.<attr> reference used anywhere in the
project must actually exist on the real curses module. This is what would
have caught curses.has_color() (the real API is curses.has_colors()) without
needing a live terminal/pty for the whole test suite."""
import ast
import curses
import pathlib
import unittest

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _curses_attrs_used_in(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "curses"
        ):
            found.add(node.attr)
    return found


class CursesApiUsageTests(unittest.TestCase):
    def test_every_curses_attribute_referenced_actually_exists(self):
        py_files = list(PROJECT_ROOT.glob("*.py")) + list(PROJECT_ROOT.glob("scc/*.py"))
        missing: dict[str, set[str]] = {}
        for path in py_files:
            attrs = _curses_attrs_used_in(path)
            bad = {a for a in attrs if not hasattr(curses, a)}
            if bad:
                missing[str(path.relative_to(PROJECT_ROOT))] = bad
        self.assertEqual(missing, {}, f"references to nonexistent curses attributes: {missing}")


if __name__ == "__main__":
    unittest.main()
