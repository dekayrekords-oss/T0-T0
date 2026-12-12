"""Export real offline preview assets; never connect to or activate Toto."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import wave

from PIL import Image, ImageDraw

from reactions.catalog import all_reactions
from reactions.sounds import render_pcm16, RATE
from reactions.claude_eye import render_reaction, state_for_reaction


def export_bundle(output: Path) -> dict:
    """Create a NEW directory, refusing overwrite even for incomplete exports."""
    output = Path(output)
    output.mkdir(exist_ok=False)
    assets = output / "assets"
    assets.mkdir()
    rows = all_reactions()
    catalog = {"schema_version": 1, "motion_enabled": False, "deployed": False,
               "reaction_count": len(rows), "reactions": rows,
               "display_renderer": "claude_body_eye",
               "preview_eye_states": {r["id"]: state_for_reaction(r["id"]) for r in rows}}
    payload = json.dumps(catalog, ensure_ascii=True, sort_keys=True, indent=2)
    (output / "catalog.json").write_text(payload + "\n", encoding="utf-8")
    (output / "catalog.js").write_text("window.TOTO_REACTIONS = " + payload + ";\n", encoding="utf-8")
    source = Path(__file__).parent
    shutil.copyfile(source / "gallery.html", output / "index.html")
    shutil.copyfile(source / "gallery.js", output / "gallery.js")
    sheet = Image.new("RGB", (2400, 2160), "#050b16")
    overview = Image.new("RGB", (1440, 1350), "#050b16")
    for i, r in enumerate(rows):
        # Single-play APNG with a neutral model start/end, no loop or flashing.
        frames = [render_reaction(r["id"], r["duration_ms"] * n / 12) for n in range(13)]
        durations = [r["duration_ms"] // 13] * 13
        durations[-1] += r["duration_ms"] - sum(durations)
        frames[0].save(assets / (r["id"] + ".png"), save_all=True,
                       append_images=frames[1:], duration=durations, loop=1)
        strip = Image.new("RGB", (240 * len(frames), 240))
        for n, frame in enumerate(frames):
            strip.paste(frame, (240 * n, 0))
        strip.save(assets / (r["id"] + ".strip.png"))
        with wave.open(str(assets / (r["id"] + ".wav")), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(RATE)
            wav.writeframes(render_pcm16(r))
        x, y = (i % 20) * 120, (i // 20) * 144
        sheet.paste(frames[3].resize((120, 120)), (x, y))
        ImageDraw.Draw(sheet).text((x + 3, y + 122), r["id"], fill="#d8f5f0")
        if r["variant"] == 0:
            f = i // 10
            ox, oy = (f % 6) * 240, (f // 6) * 270
            overview.paste(frames[3], (ox, oy))
            ImageDraw.Draw(overview).text((ox + 12, oy + 242), r["family"], fill="#d8f5f0")
    sheet.save(output / "contact-sheet.png")
    overview.save(output / "family-overview.png")
    files = {str(p.relative_to(output)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(output.rglob("*")) if p.is_file()}
    manifest = {"complete": True, "reaction_count": len(rows), "animated_png_count": len(rows),
                "wav_count": len(rows), "frame_strip_count": len(rows), "rate_hz": RATE, "channels": 1,
                "motion_enabled": False, "physically_auditioned": False,
                "physical_gestures_executed": 0, "deployed": False,
                "display_renderer": "claude_body_eye",
                "original_animation_count": 45,
                "display_source_sha256": hashlib.sha256((source.parent / "display/eye.py").read_bytes()).hexdigest(),
                "sha256": files}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    sums = {**files, "manifest.json": hashlib.sha256((output / "manifest.json").read_bytes()).hexdigest()}
    (output / "SHA256SUMS").write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(sums.items())), encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="NEW output directory; parent must exist")
    args = parser.parse_args()
    manifest = export_bundle(args.output)
    print(json.dumps({k: v for k, v in manifest.items() if k != "sha256"}, sort_keys=True))


if __name__ == "__main__":
    main()
