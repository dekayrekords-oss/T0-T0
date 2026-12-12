"""Write the offline preview page for the Binary language and personality features.

    python3 -m binary_language.export_preview --output output/toto-personality-preview

Refuses an existing destination. Writes catalog JSON files and one
self-contained index.html. Sound plays only after a click in the page.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from binary_language import lexicon, prosody
from personality_features import features

HERE = Path(__file__).resolve().parent


def catalog() -> dict:
    return {
        "shapes": {k: [v[0], list(v[1]), v[2]] for k, v in lexicon.SHAPES.items()},
        "levels": lexicon.LEVELS,
        "fields": [{"id": f, "root": r, "meaning": m} for f, r, m, _ in lexicon.FIELDS],
        "emotions": prosody.all_emotions(),
        "words": lexicon.all_words(),
        "features": features.all_features(),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--output", required=True)
    out = Path(ap.parse_args(argv).output)
    if out.exists():
        raise SystemExit(f"refusing existing destination {out}")
    out.mkdir(parents=True)
    data = catalog()
    (out / "binary-words.json").write_text(json.dumps(data["words"], indent=1))
    (out / "personality-features.json").write_text(json.dumps(data["features"], indent=1))
    (out / "binary-emotions.json").write_text(json.dumps(data["emotions"], indent=1))
    page = (HERE / "preview_template.html").read_text()
    page = page.replace("/*DATA*/", json.dumps(data, separators=(",", ":")).replace("</", "<\\/"))
    page = page.replace("/*ENGINE*/", (HERE / "binary_language.js").read_text())
    (out / "index.html").write_text(page)
    print(out / "index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
