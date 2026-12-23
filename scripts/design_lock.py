"""Design lock: fingerprints of every file that defines the Smart Lab Report FORMAT and DESIGN.

  uv run python scripts/design_lock.py check    # fails if a locked file changed (also run by tests)
  uv run python scripts/design_lock.py update   # approve the current design (only after the owner agreed)

The lock lives in design-lock.json. See .claude/skills/report-design-lock/SKILL.md.
"""

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK_FILE = ROOT / "design-lock.json"

# Files and folders whose content IS the report format/design. Data, rules and AI code are NOT here,
# so value extraction, ranges and advice can keep improving without touching the look.
LOCKED: tuple[str, ...] = (
    "src/app/static/css/input.css",
    "src/app/templates/report",  # every section template, web + print wrappers
    "src/app/templates/partials/macros.html",
    "src/app/templates/partials/logo.html",
    "src/app/services/report/sections.py",  # the 18 sections and their order
    "src/app/services/report/svg_charts.py",  # gauges, scales, charts
    "src/app/services/report/icons.py",  # icon set + colour identities
    "src/app/services/report/visuals.py",  # which visual each test type gets
    "src/app/services/bodymap/stage.py",  # body map stage: icons, links, colours
    "src/app/services/bodymap/illustrated.py",  # body map figure: the medical illustration
    "src/app/services/bodymap/categories.py",  # body-map test categories and positions
    "src/app/services/pdf/export.py",  # PDF page layout, header/footer, numbering
)


def _files() -> list[Path]:
    out: list[Path] = []
    for item in LOCKED:
        p = ROOT / item
        out += sorted(f for f in p.rglob("*") if f.is_file()) if p.is_dir() else [p]
    return out


def fingerprints() -> dict[str, str]:
    return {
        str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for f in _files()
    }


def diff() -> list[str]:
    """Human-readable list of differences against the approved lock (empty = design unchanged)."""
    if not LOCK_FILE.exists():
        return ["design-lock.json is missing — run: make design-lock-update"]
    approved: dict[str, str] = json.loads(LOCK_FILE.read_text())["files"]
    now = fingerprints()
    out = [f"changed : {f}" for f in sorted(now) if f in approved and approved[f] != now[f]]
    out += [f"added   : {f}" for f in sorted(set(now) - set(approved))]
    out += [f"removed : {f}" for f in sorted(set(approved) - set(now))]
    return out


def update() -> None:
    LOCK_FILE.write_text(
        json.dumps(
            {
                "_note": "Approved report format/design. Change only with the owner's OK: make design-lock-update",
                "files": fingerprints(),
            },
            indent=1,
        )
        + "\n"
    )


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "update":
        update()
        print(f"Design lock updated: {len(fingerprints())} files approved.")
    elif cmd == "check":
        problems = diff()
        if problems:
            print("DESIGN LOCK: the report format/design was changed:")
            print("\n".join("  " + p for p in problems))
            print("If the owner approved this change, run: make design-lock-update")
            sys.exit(1)
        print(f"Design lock OK: {len(fingerprints())} files unchanged.")
    else:
        sys.exit("usage: design_lock.py check|update")
