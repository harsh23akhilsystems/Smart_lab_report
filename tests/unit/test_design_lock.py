"""Fails when the approved report format/design changes without the owner's approval.

To approve a design change the owner asked for: make design-lock-update
See .claude/skills/report-design-lock/SKILL.md.
"""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "design_lock", Path(__file__).parents[2] / "scripts" / "design_lock.py"
)
assert _spec and _spec.loader
design_lock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(design_lock)


def test_report_design_is_unchanged() -> None:
    problems = design_lock.diff()
    assert not problems, (
        "The approved report format/design changed:\n  "
        + "\n  ".join(problems)
        + "\nIf the owner approved this design change, run: make design-lock-update"
    )


def test_lock_covers_the_whole_report() -> None:
    files = set(design_lock.fingerprints())
    assert "src/app/static/css/input.css" in files
    assert "src/app/services/report/sections.py" in files
    assert sum(f.startswith("src/app/templates/report/sections/") for f in files) == 17
