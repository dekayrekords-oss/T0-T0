import hashlib, json, struct
from pathlib import Path
import pytest
from saved_depth_replay import replay_legacy, compare, BYTES, WIDTH, HEIGHT

def make(tmp, value=1000):
    root=tmp/'a'; root.mkdir()
    payload=struct.pack('<%dH'%(WIDTH*HEIGHT), *([value]* (WIDTH*HEIGHT)))
    frames=[]
    for i in range(3):
        name=f'frame-{i+1:03d}.depth16'; (root/name).write_bytes(payload)
        frames.append({'filename':name,'metadata':{'width':640,'height':480,'encoding':'16UC1','step':1280,'is_bigendian':False,'frame_id':'kinect_depth_optical_frame','source_stamp_unix':1.0+i,'checked_at_unix':1.1+i,'source_age_at_capture_s':.1,'receipt_processing_s':.1,'byte_count':BYTES,'sha256':hashlib.sha256(payload).hexdigest()}})
    m={'schema':'toto-stationary-depth-capture-v1','completed':True,'evidence_kind':'offline_archive','captured_frames':3,'frames':frames}
    raw=(root/'manifest.json'); raw.write_text(json.dumps(m)); return root,hashlib.sha256(raw.read_bytes()).hexdigest(),payload

def test_replay_and_compare(tmp_path):
    root, pin, payload=make(tmp_path); out=replay_legacy(root,pin)
    assert out['authority_false'] and out['frames'][0]['valid_pixels']==BYTES//2
    other=tmp_path/'b'; other.mkdir(); (other/'frame-001.depth16').write_bytes(struct.pack('<%dH'%(WIDTH*HEIGHT), *([0]*(WIDTH*HEIGHT))))
    assert compare(root/'frame-001.depth16',other/'frame-001.depth16')['returned_to_unknown']==BYTES//2

@pytest.mark.parametrize('bad', ['bad','0'*64])
def test_bad_manifest_pin(tmp_path,bad):
    root,_,_=make(tmp_path)
    with pytest.raises(ValueError): replay_legacy(root,bad)

def test_truncated_and_pixel_overflow(tmp_path):
    root,pin,_=make(tmp_path); (root/'frame-001.depth16').write_bytes(b'x')
    with pytest.raises(ValueError): replay_legacy(root,pin)
    again=tmp_path/'again'; again.mkdir(); root,pin,_=make(again); (root/'frame-001.depth16').write_bytes(struct.pack('<%dH'%(WIDTH*HEIGHT), *([10001]*(WIDTH*HEIGHT))))
    root.joinpath('manifest.json').write_text(root.joinpath('manifest.json').read_text())
    with pytest.raises(ValueError): replay_legacy(root,pin)
