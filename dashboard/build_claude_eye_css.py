"""Build the browser eye-sprite CSS from the canonical Claude eye renderer.

The command is deliberately offline and inert by default: it prints a CSS
artifact, or writes only the path explicitly supplied with ``--output``.
No dashboard, network, audio, or device code is imported.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import struct
import zlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from display import eye

FPS = 4
FRAME_COUNT = 32
SIZE = 240
SPRITE_STATES = {
    "calm": eye.MOOD_STATES["calm"],
    "curious": eye.MOOD_STATES["curious"],
    "content": eye.MOOD_STATES["content"],
    "delighted": eye.MOOD_STATES["delighted"],
    "uncertain": eye.MOOD_STATES["uncertain"],
    "sleepy": eye.MOOD_STATES["sleepy"],
    "think": "think",
    "talk": "talk",
}

# These rules are layout/accessibility behavior, not artwork. Keep them in the
# generated artifact so a mechanical replacement of character.css preserves it.
LAYOUT_CSS = """#lumen-reason{min-height:36px}#lumen-body{font-size:11px;line-height:1.5}
.memory-item{max-width:720px;border-top:1px solid #354b55;padding:12px 0}
.memory-item p{white-space:pre-wrap;overflow-wrap:anywhere}
.memory-item button{margin-right:8px;font-size:12px}
.face-only main>:not(.companion-card){display:none!important}
.face-only .companion-card{grid-template-columns:1fr}
.face-only .presence{max-width:none}
.face-only #lumen-face.face{width:min(100%,50vh,440px)}
.face-only #lumen-body{max-width:430px;margin:10px auto}
"""


def _png(frame) -> bytes:
    # A fixed PNG Sub filter (prior-row prediction) is both deterministic and
    # substantially smaller than Pillow's per-row heuristic for these glowing
    # animation strips. It is lossless: tests decode every emitted pixel.
    if frame.mode != "RGB":
        raise ValueError("sprite must be RGB")
    width, height = frame.size
    raw = frame.tobytes()
    bpp = 3
    rows = []
    for y in range(height):
        start, end = y * width * bpp, (y + 1) * width * bpp
        row = raw[start:end]
        previous = raw[start - width * bpp:start] if y else bytes(len(row))
        rows.append(bytes([2]) + bytes((value - prior) & 255 for value, prior in zip(row, previous)))

    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload +
                struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b""))


def _strip(state: str) -> bytes:
    strip = eye.Image.new("RGB", (SIZE * FRAME_COUNT, SIZE))
    for index in range(FRAME_COUNT):
        frame = eye.render_eye(state, index / FPS)
        if frame.size != (SIZE, SIZE) or frame.mode != "RGB":
            raise ValueError("canonical eye renderer returned unexpected frame")
        strip.paste(frame, (index * SIZE, 0))
    return _png(strip)


def build() -> str:
    source = Path(eye.__file__).resolve()
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    blocks = [
        "/* GENERATED FILE: dashboard/build_claude_eye_css.py; do not hand-edit. */",
        f"/* renderer_sha256={source_hash} frame_size={SIZE} frames={FRAME_COUNT} fps={FPS} */",
        "/* Claude display.eye artwork only; no face geometry or control authority. */",
        "#lumen-face.face{position:relative;display:block;width:min(100%,240px);height:auto!important;aspect-ratio:1 / 1;margin-inline:auto;border-radius:0;overflow:hidden;background:transparent!important;box-shadow:none!important}",
        "#lumen-face.face> .eyes,#lumen-face.face> .mouth{visibility:hidden}",
        "#lumen-face.face::before{content:\"\";position:absolute;inset:0;width:100%;height:100%;background-repeat:no-repeat;background-image:var(--toto-eye-uncertain,none);background-position:0 0;background-size:3200% 100%;image-rendering:auto;animation-timing-function:steps(1,end);animation-iteration-count:infinite;animation-duration:8s}",
    ]
    for name, state in SPRITE_STATES.items():
        selector = f'#lumen-face.face[data-mood="{name}"]::before'
        if name == "think":
            selector += ",#lumen-face.face.thinking::before"
        elif name == "talk":
            selector += ",#lumen-face.face.speaking::before"
        blocks.append(f'{selector}{{background-image:var(--toto-eye-{name},none);animation-name:toto-claude-eye-{name}}}')
        # Each of the 32 frames is held for a full 250 ms, including the last.
        # A simple steps(31) 0..100% loop never visibly holds frame 31.
        timeline = ''.join(f'{index * 100 / FRAME_COUNT:g}%{{background-position:{index * 100 / (FRAME_COUNT - 1):.10f}% 0}}'
                           for index in range(FRAME_COUNT))
        blocks.append('@keyframes toto-claude-eye-' + name + '{' + timeline + '100%{background-position:100% 0}}')
    blocks.extend([
        "@media(prefers-reduced-motion:reduce){#lumen-face.face::before{animation:none!important;background-position:0 0}}",
        LAYOUT_CSS,
    ])
    return "\n".join(blocks)


def build_js() -> str:
    """Return a CSP-safe, page-local Blob installer for the generated PNGs."""
    values = {}
    for name, state in SPRITE_STATES.items():
        values[name] = base64.b64encode(_png(_sprite(state))).decode('ascii')
    payload = json.dumps(values, separators=(',', ':'), sort_keys=True)
    return """/* GENERATED CLAUDE EYE SPRITES; CSP-safe Blob URLs; no device authority. */
(function(){'use strict';
if(typeof Blob!=='function'||typeof atob!=='function'||typeof URL==='undefined'||typeof URL.createObjectURL!=='function'||typeof URL.revokeObjectURL!=='function'||typeof addEventListener!=='function')return;
const encoded=%s;const urls=[];const names=Object.keys(encoded);let active=false;
function bytes(s){const b=atob(s),a=new Uint8Array(b.length);for(let i=0;i<b.length;i++)a[i]=b.charCodeAt(i);return a}
function revoke(){const el=document.getElementById('lumen-face');for(const u of urls)URL.revokeObjectURL(u);urls.length=0;if(el)for(const n of names)el.style.removeProperty('--toto-eye-'+n);active=false}
function install(){const el=document.getElementById('lumen-face');if(!el||active)return;const made=[];try{for(const n of names){const u=URL.createObjectURL(new Blob([bytes(encoded[n])],{type:'image/png'}));made.push(u);el.style.setProperty('--toto-eye-'+n,'url("'+u+'")')}urls.push(...made);active=true}catch(_){for(const u of made)URL.revokeObjectURL(u);for(const n of names)el.style.removeProperty('--toto-eye-'+n)}}
install();addEventListener('pagehide',revoke);addEventListener('pageshow',install);
})();
""" % payload


def _sprite(state):
    strip = eye.Image.new("RGB", (SIZE * FRAME_COUNT, SIZE))
    for index in range(FRAME_COUNT):
        strip.paste(eye.render_eye(state, index / FPS), (index * SIZE, 0))
    return strip


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, help="write generated CSS")
    parser.add_argument("--output-css", type=Path, help="alias for --output")
    parser.add_argument("--output-js", type=Path, help="write generated CSP-safe JS")
    parser.add_argument("--check", type=Path, help="compare generated CSS with a file")
    parser.add_argument("--check-js", type=Path, help="compare generated JS with a file")
    args = parser.parse_args(argv)
    css_output = args.output or args.output_css
    if sum(bool(x) for x in (css_output, args.output_js, args.check, args.check_js)) > 1:
        parser.error("choose one output/check target")
    text = build() if not (args.output_js or args.check_js) else build_js()
    check = args.check or args.check_js
    if check:
        try:
            actual = check.read_text(encoding="utf-8")
        except OSError:
            return 1
        return 0 if actual == text else 1
    target = css_output or args.output_js
    if target:
        target.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
