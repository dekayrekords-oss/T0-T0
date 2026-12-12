"""Copy only verified authored eye sprites from a new offline gallery export."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PIL import Image
from reactions.catalog import all_reactions


def export(source):
    source = Path(source).resolve(strict=True)
    manifest = json.loads((source / "manifest.json").read_text())
    expected_source = hashlib.sha256((ROOT / "display/eye.py").read_bytes()).hexdigest()
    if (manifest.get("display_renderer") != "claude_body_eye"
            or manifest.get("display_source_sha256") != expected_source
            or manifest.get("reaction_count") != 300 or manifest.get("complete") is not True):
        raise ValueError("wrong or incomplete Claude animation export")
    target = Path(__file__).parent / "app/src/main/assets/claude-eye"
    if target.exists():
        raise FileExistsError("preserve existing authored assets; verify instead of overwrite")
    rows = all_reactions()
    hashes = {}
    for reaction in rows:
        name = "assets/" + reaction["id"] + ".strip.png"
        path = source / name
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        if path.is_symlink() or sha != manifest["sha256"].get(name):
            raise ValueError("animation payload mismatch")
        with Image.open(path) as image:
            if image.format != "PNG" or image.size != (3120, 240) or getattr(image, "n_frames", 1) != 1:
                raise ValueError("bounded thirteen-frame PNG strip required")
            image.load()
        hashes[reaction["id"] + ".png"] = sha
    target.mkdir()
    for reaction in rows:
        shutil.copyfile(source / ("assets/" + reaction["id"] + ".strip.png"), target / (reaction["id"] + ".png"))
    provenance = dict(schema_version=1, renderer="display/eye.py", source_sha256=expected_source,
                      original_animation_count=45, reaction_count=300, frame_count=13,
                      frame_width=240, frame_height=240, actuator_authority=False,
                      files=hashes)
    (target / "manifest.json").write_text(json.dumps(provenance, indent=2) + "\n")
    for name, sha in hashes.items():
        if hashlib.sha256((target / name).read_bytes()).hexdigest() != sha:
            raise ValueError("native asset readback mismatch")
    print(json.dumps(dict(verified_sprites=len(hashes), source_sha256=expected_source,
                          target=str(target), physical_actions=0)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    export(parser.parse_args().source)
