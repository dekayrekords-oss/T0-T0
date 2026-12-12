// Mechanical bundle: no dependencies, extra routes, or server restart needed.
const fs = require('node:fs');
const path = require('node:path');
const output = ['live_view.js', 'simulator.js'].map(name =>
  fs.readFileSync(path.join(__dirname, name), 'utf8')).join('\n');
const destination = path.join(__dirname, 'app.js');
if (process.argv.includes('--check')) {
  if (fs.readFileSync(destination, 'utf8') !== output) {
    throw new Error('app.js is out of date; run node dashboard/build_assets.js');
  }
} else {
  fs.writeFileSync(destination, output);
}
