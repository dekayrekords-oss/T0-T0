"""Generate presentation-only native face data from Toto's canonical catalog."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from reactions.catalog import all_reactions  # noqa: E402


def content():
    lines = ["toto-face-v1"]
    for row in all_reactions():
        display = row["display"]
        values = [row["id"], row["label"], row["duration_ms"],
                  *[display[key] for key in ("eye_shape", "mouth", "accent", "color",
                                             "gaze_x", "gaze_y", "brow", "amplitude", "phase")]]
        fields = [str(value) for value in values]
        if any("\t" in field or "\n" in field or "\r" in field for field in fields):
            raise ValueError("unsafe presentation field")
        lines.append("\t".join(fields))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    target = Path(__file__).parent / "app/src/main/assets/reactions.tsv"
    if sys.argv[1:] == ["--check"]:
        if target.read_text(encoding="utf-8") != content():
            raise SystemExit("native face data differs from canonical catalog")
        print("300 canonical native face rows match")
    elif not sys.argv[1:]:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content(), encoding="utf-8")
        print("exported 300 presentation-only native face rows")
    else:
        raise SystemExit("usage: export_reactions.py [--check]")
