import hashlib
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path

from kinect_floor_diagnostic import analyze_archive, read_bounded
from kinect_stationary_capture import StationaryCapture, save_capture, AUTHORITY
from test_kinect_depth_probe import BOOT, msg, runtime

SERIAL='A00364A06084102A'
ROI=(160,320,320,120)


def model():
    return {'factory_model_only': dict(schema='toto-kinect-factory-model-only-v1',
        serial=SERIAL, boot=BOOT, driver_sha256='a'*64, driver_hash_kind='configured_pin_only',
        model=dict(kind='libfreenect_zero_plane_v1', reference_distance_mm=120,
                   reference_pixel_size_mm=.10419999808073044), image=None, stamp=None,
        source_binding_verified=False, geometry_usable=False, coverage_qualified=False,
        navigation_valid=False, motion_authorized=False)}


def floor_bytes(big=False, padding=0):
    rows=[]
    for v in range(480):
        zmm = round(.25*1000/((v-240)*2*.10419999808073044/120)) if v>280 else 0
        rows.append(struct.pack('>H' if big else '<H', zmm)*640+b'\xff'*padding)
    return b''.join(rows)


class DiagnosticTests(unittest.TestCase):
    def fixture(self, directory, raw=None, *, big=False, padding=0):
        data=floor_bytes(big,padding) if raw is None else raw
        image=msg(data=data, endian=big)
        image.step=1280+padding
        capture=StationaryCapture(BOOT, samples=1, clock=lambda:1., node_clock=lambda:100.1)
        policy=lambda: runtime(drive_gate_absent=True)
        self.assertIsNotNone(capture.receive(image,policy))
        save_capture(capture,directory,policy)
        return directory/'manifest.json'

    def analyze(self, path, evidence=None, roi=ROI, **updates):
        args=dict(expected_boot=BOOT,expected_serial=SERIAL,roi_xywh=roi)
        args.update(updates)
        result=analyze_archive(path, model() if evidence is None else evidence, **args)
        self.assertTrue(all(result[k] is False for k in AUTHORITY))
        self.assertIsNone(result['body_pitch_deg'])
        self.assertIsNone(result['base_from_optical'])
        json.dumps(result,allow_nan=False)
        return result

    def edit_manifest(self,path,change):
        data=json.loads(path.read_text())
        change(data)
        path.write_text(json.dumps(data))

    def test_exact_raw_floor_candidate_not_qualified_floor(self):
        with tempfile.TemporaryDirectory() as temp:
            result=self.analyze(self.fixture(Path(temp)/'capture'))
            self.assertTrue(result['completed'])
            frame=result['frames'][0]
            self.assertTrue(frame['plane']['plane_fit_valid'])
            self.assertTrue(frame['plane']['candidate_floor_compatible'])
            self.assertAlmostEqual(frame['candidate_surface_distance_from_optical_origin_m'],.25,delta=.002)
            self.assertGreater(frame['sampled_pixels'],1000)
            self.assertEqual(frame['unknown_sampled_pixels'],0)

    def test_big_endian_stride_padding_not_projected(self):
        with tempfile.TemporaryDirectory() as temp:
            result=self.analyze(self.fixture(Path(temp)/'capture',big=True,padding=16))
            self.assertTrue(result['completed'])
            self.assertTrue(result['frames'][0]['plane']['plane_fit_valid'])

    def test_wall_cannot_become_floor(self):
        with tempfile.TemporaryDirectory() as temp:
            result=self.analyze(self.fixture(Path(temp)/'capture',raw=struct.pack('<H',1000)*640*480))
            plane=result['frames'][0]['plane']
            self.assertTrue(plane['plane_fit_valid'])
            self.assertFalse(plane['candidate_floor_compatible'])

    def test_unknown_and_saturation_do_not_become_points(self):
        for value in (0,10000):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp:
                result=self.analyze(self.fixture(Path(temp)/'capture',raw=struct.pack('<H',value)*640*480))
                self.assertTrue(result['completed'])
                frame=result['frames'][0]
                self.assertEqual(frame['projected_samples'],0)
                self.assertEqual(frame['sampled_pixels'],frame['unknown_sampled_pixels'])
                self.assertFalse(frame['plane']['plane_fit_valid'])

    def test_raw_tamper_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path=self.fixture(Path(temp)/'capture')
            raw=path.parent/'frame-001.depth16'
            raw.write_bytes(b'bad')
            self.assertFalse(self.analyze(path)['completed'])

    def test_bad_pixel_outside_selected_roi_rejects_whole_frame(self):
        with tempfile.TemporaryDirectory() as temp:
            path=self.fixture(Path(temp)/'capture')
            raw=bytearray((path.parent/'frame-001.depth16').read_bytes())
            struct.pack_into('<H',raw,0,10001)
            (path.parent/'frame-001.depth16').write_bytes(raw)
            self.edit_manifest(path,lambda d:d['frames'][0]['metadata'].update(sha256=hashlib.sha256(raw).hexdigest()))
            self.assertFalse(self.analyze(path)['completed'])

    def test_roi_bounds_and_types(self):
        with tempfile.TemporaryDirectory() as temp:
            path=self.fixture(Path(temp)/'capture')
            for roi in ((True,320,320,120),(0,0,641,480),(0,0,4,4),(-1,0,8,8),'bad'):
                with self.subTest(roi=roi):
                    self.assertFalse(self.analyze(path,roi=roi)['completed'])

    def test_identity_mismatch_and_missing_expectations(self):
        with tempfile.TemporaryDirectory() as temp:
            path=self.fixture(Path(temp)/'capture')
            for updates in ({'expected_boot':None},{'expected_boot':'bad'},
                            {'expected_serial':None},{'expected_serial':'other'}):
                self.assertFalse(self.analyze(path,**updates)['completed'])

    def test_unbounded_or_qualified_model_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            path=self.fixture(Path(temp)/'capture')
            for key,value in (('reference_distance_mm',0),('reference_pixel_size_mm',True),
                              ('reference_distance_mm',float('nan'))):
                evidence=model(); evidence['factory_model_only']['model'][key]=value
                self.assertFalse(self.analyze(path,evidence)['completed'])
            evidence=model(); evidence['factory_model_only']['geometry_usable']=True
            self.assertFalse(self.analyze(path,evidence)['completed'])

    def test_manifest_authority_and_path_traversal_rejected(self):
        for change in (lambda d:d.update(motion_authorized=True),
                       lambda d:d.update(completed=False),
                       lambda d:d['frames'][0].update(filename='../outside.depth16')):
            with tempfile.TemporaryDirectory() as temp:
                path=self.fixture(Path(temp)/'capture')
                self.edit_manifest(path,change)
                self.assertFalse(self.analyze(path)['completed'])

    def test_freshness_and_timestamps_rejected(self):
        for update in ({'source_age_at_capture_s':.6},{'checked_at_unix':101.},
                       {'checked_at_unix':99.},{'receipt_processing_s':True},
                       {'source_age_at_capture_s':float('nan')}):
            with tempfile.TemporaryDirectory() as temp:
                path=self.fixture(Path(temp)/'capture')
                self.edit_manifest(path,lambda d:d['frames'][0]['metadata'].update(update))
                self.assertFalse(self.analyze(path)['completed'])

    def test_symlink_and_oversize_read_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            target=root/'target'; target.write_bytes(b'123456')
            link=root/'link'; link.symlink_to(target)
            with self.assertRaises(OSError):read_bounded(link,100)
            with self.assertRaises(ValueError):read_bounded(target,3)
            with self.assertRaises(ValueError):read_bounded(root,100)
            fifo=root/'fifo'; os.mkfifo(fifo)
            with self.assertRaises(ValueError):read_bounded(fifo,100)


if __name__=='__main__':
    unittest.main()
