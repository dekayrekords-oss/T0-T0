import base64
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import build_claude_eye_css as builder
from display import eye


class ClaudeEyeCssTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = builder.build()
        cls.js = builder.build_js()

    def test_deterministic_and_bounded(self):
        self.assertEqual(self.css, builder.build())
        self.assertEqual(self.js, builder.build_js())
        self.assertLess(len(self.js.encode()), 3 * 1024 * 1024)
        self.assertIn(f"renderer_sha256={__import__('hashlib').sha256(Path(eye.__file__).read_bytes()).hexdigest()}", self.css)

    def test_mapping_and_animation_contract(self):
        for name in builder.SPRITE_STATES:
            self.assertIn(f'data-mood="{name}"', self.css)
            self.assertIn(f'"{name}":', self.js)
            self.assertIn(f'@keyframes toto-claude-eye-{name}', self.css)
        self.assertIn('#lumen-face.face.thinking::before', self.css)
        self.assertIn('#lumen-face.face.speaking::before', self.css)
        self.assertIn('background-size:3200% 100%', self.css)
        self.assertIn('animation-timing-function:steps(1,end)', self.css)
        self.assertIn('96.875%{background-position:100.0000000000% 0}', self.css)
        self.assertIn('aspect-ratio:1 / 1', self.css)
        self.assertIn('height:auto!important', self.css)
        self.assertIn('.face-only .companion-card{grid-template-columns:1fr}', self.css)
        self.assertNotIn('data:image', self.css)
        self.assertIn('background-position:100% 0', self.css)
        self.assertIn('prefers-reduced-motion:reduce', self.css)

    def test_all_256_frames_decode_to_canonical_pixels(self):
        for name, state in builder.SPRITE_STATES.items():
            match = re.search(rf'"{re.escape(name)}":"([A-Za-z0-9+/=]+)"', self.js)
            self.assertIsNotNone(match, name)
            strip = Image.open(__import__('io').BytesIO(base64.b64decode(match.group(1)))).convert('RGB')
            self.assertEqual(strip.size, (builder.SIZE * builder.FRAME_COUNT, builder.SIZE))
            for index in range(builder.FRAME_COUNT):
                expected = eye.render_eye(state, index / builder.FPS)
                actual = strip.crop((index * builder.SIZE, 0, (index + 1) * builder.SIZE, builder.SIZE))
                self.assertEqual(actual.tobytes(), expected.tobytes(), (name, index))

    def test_check_and_explicit_output(self):
        root = Path(__file__).resolve().parent.parent / 'output'
        # Independent test runs must not overwrite or unlink each other's outputs.
        with tempfile.TemporaryDirectory(prefix='test-claude-eye-css.', dir=root) as temp:
            path = Path(temp) / 'generated.css'
            js_path = Path(temp) / 'generated.js'
            subprocess.run([sys.executable, str(Path(__file__).with_name('build_claude_eye_css.py')), '--output', str(path)], check=True)
            self.assertEqual(subprocess.run([sys.executable, str(Path(__file__).with_name('build_claude_eye_css.py')), '--check', str(path)]).returncode, 0)
            subprocess.run([sys.executable, str(Path(__file__).with_name('build_claude_eye_css.py')), '--output-js', str(js_path)], check=True)
            self.assertEqual(subprocess.run([sys.executable, str(Path(__file__).with_name('build_claude_eye_css.py')), '--check-js', str(js_path)]).returncode, 0)

    def test_js_node_runtime_rebuilds_without_duplicate_urls(self):
        import json
        script = """const vm=require('vm');let made=0,revoked=0,events={};
const style={setProperty(){},removeProperty(){}};const el={style};
global.document={getElementById:()=>el};global.atob=s=>Buffer.from(s,'base64').toString('binary');
global.Uint8Array=Uint8Array;global.Blob=function(){};global.URL={createObjectURL:()=>{made++;return 'blob:'+made},revokeObjectURL:()=>revoked++};
global.addEventListener=(n,fn)=>events[n]=fn;"""
        # Generate the JS text without importing the module in Node.
        js = self.js.replace('\\', '\\\\').replace('`', '\\`')
        script += "vm.runInThisContext(`" + js + "`);"
        script += "events.pageshow();console.log(JSON.stringify({initial:made}));events.pagehide();events.pageshow();events.pagehide();events.pageshow();console.log(JSON.stringify({made,revoked}));"
        with tempfile.NamedTemporaryFile('w', suffix='.js', encoding='utf-8') as stream:
            stream.write(script); stream.flush()
            result = subprocess.run(['node', stream.name], text=True, capture_output=True, check=True)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(rows[0]['initial'], 8)
        self.assertEqual(rows[-1], {'made': 24, 'revoked': 16})

    def test_partial_failure_cleans_urls_and_retries_but_no_target_does_nothing(self):
        import json
        script = """const vm=require('vm');const source=JSON.parse(require('fs').readFileSync(0,'utf8'));
function run({missing=false,unsupported=false,failAt=0}={}){
let made=0,revoked=0,calls=0;const events={},props=new Map();
const el={style:{setProperty:(k,v)=>props.set(k,v),removeProperty:k=>props.delete(k)}};
const box={document:{getElementById:()=>missing?null:el},Uint8Array,
atob:s=>Buffer.from(s,'base64').toString('binary'),Blob:unsupported?undefined:function(){},
URL:{createObjectURL:()=>{if(++calls===failAt)throw Error('fixture');return 'blob:'+(++made)},revokeObjectURL:()=>revoked++},
addEventListener:(n,f)=>events[n]=f};vm.runInNewContext(source,box);
const initial={made,revoked,properties:props.size};
if(events.pageshow)events.pageshow();const retry={made,revoked,properties:props.size};
if(events.pagehide)events.pagehide();
return {initial,retry,final:{made,revoked,properties:props.size}};}
console.log(JSON.stringify({failure:run({failAt:4}),missing:run({missing:true}),unsupported:run({unsupported:true})}));"""
        result = subprocess.run(['node', '-e', script], input=json.dumps(self.js), capture_output=True, text=True, check=True)
        values = json.loads(result.stdout)
        self.assertEqual(values['failure']['initial'], {'made': 3, 'revoked': 3, 'properties': 0})
        self.assertEqual(values['failure']['retry'], {'made': 11, 'revoked': 3, 'properties': 8})
        self.assertEqual(values['failure']['final'], {'made': 11, 'revoked': 11, 'properties': 0})
        for key in ('missing', 'unsupported'):
            for phase in values[key].values():
                self.assertEqual(phase, {'made': 0, 'revoked': 0, 'properties': 0})


if __name__ == '__main__':
    unittest.main()
