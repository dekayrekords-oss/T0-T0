const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(__dirname+'/live_view.js', 'utf8');
const code = source.slice(source.indexOf('function imuPreview(){'), source.indexOf('setInterval(imuPreview,750);'));

test('IMU UI labels raw data and invalidates stale, paused and lost connections', () => {
  const elements = {'imu-status': {}, 'imu-readings': {}};
  const context = {paused: false, observedOdomAt: 100, performance: {now: () => 100},
    $: id => elements[id], latest: {imu: {fresh: true, samples: 10, communication_errors: 0,
      sample: {sensors: {accelerometer: true, gyroscope: true, magnetometer: true, barometer: true},
        attitude_deg: {roll: 1, pitch: 2, yaw: 3}, gyro_raw: [0, 1, -1],
        accelerometer_raw: [0, 0, 500], magnetometer_raw: [1, 2, 3], i2c_errors: 1}}}};
  vm.createContext(context); vm.runInContext(code, context);
  context.imuPreview();
  assert.equal(elements['imu-status'].className, 'live');
  assert.match(elements['imu-readings'].textContent, /Gyro raw XYZ: 0, 1, -1/);
  assert.match(elements['imu-readings'].textContent, /FC altitude: unavailable/);
  assert.match(elements['imu-readings'].textContent, /not calibrated robot heading/);
  assert.match(elements['imu-readings'].textContent, /not floor clearance/);
  context.latest.imu.sample.barometric_altitude_m = -6.73;
  context.imuPreview();
  assert.match(elements['imu-readings'].textContent, /FC altitude: -6.73 m/);
  assert.match(elements['imu-readings'].textContent, /Compass raw XYZ: 1, 2, 3/);
  context.latest.imu.sample.sensors = {};
  context.imuPreview();
  assert.match(elements['imu-readings'].textContent, /Compass raw XYZ: unavailable/);
  assert.match(elements['imu-readings'].textContent, /Gyro raw XYZ: unavailable/);
  assert.match(elements['imu-readings'].textContent, /FC altitude: unavailable/);
  assert.match(elements['imu-readings'].textContent, /Board attitude: roll unavailable/);
  context.latest.imu.fresh = false; context.imuPreview();
  assert.equal(elements['imu-status'].className, 'stale');
  assert.doesNotMatch(elements['imu-readings'].textContent, /Gyro raw/);
  context.latest.imu.fresh = true; context.performance.now = () => 3000; context.imuPreview();
  assert.equal(elements['imu-status'].className, 'stale');
  context.paused = true; context.imuPreview();
  assert.equal(elements['imu-status'].textContent, 'Screen paused');
  context.paused = false; context.latest = null; context.imuPreview();
  assert.equal(elements['imu-status'].className, 'stale');
  context.performance.now = () => 100;
  context.latest = {imu: {fresh: true, sample: null}}; context.imuPreview();
  assert.equal(elements['imu-status'].className, 'stale');
});
