"""Bundle the interactive V14 preview with npm three@0.147.0, including its license."""
from pathlib import Path
import json
import re
import sys

def bundle(three):
    here = Path(__file__).resolve().parent
    assert json.loads((three / 'package.json').read_text())['version'] == '0.147.0'
    page = (here / 'index.html').read_text()
    page = re.sub(r'<link [^>]+>', '', page)
    paths = ['build/three.min.js', 'examples/js/loaders/GLTFLoader.js', 'examples/js/controls/OrbitControls.js']
    for name in paths:
        url = 'https://cdn.jsdelivr.net/npm/three@0.147.0/' + name
        original = '<script src="' + url + '"></script>'
        assert original in page
        page = page.replace(original, '<script>\n' + (three / name).read_text() + '\n</script>')
    page = page.replace('<script src="viewer_glb.js"></script>', '<script>' + (here / 'viewer_glb.js').read_text() + '</script>')
    assert '<script src=' not in page
    page = page.replace('<title>', '<!--\n' + (three / 'LICENSE').read_text() + '\n-->\n<title>', 1)
    target = here.parents[3] / 'previews/T0-T0.html'
    target.parent.mkdir(exist_ok=True)
    target.write_text(page)

if __name__ == '__main__':
    bundle(Path(sys.argv[1]))
