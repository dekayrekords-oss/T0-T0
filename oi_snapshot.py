"""Roomba Query List snapshot, packet order verified on this 531."""
import struct

PACKETS = (35,7,9,10,11,12,43,44,41,42)
REQUEST = bytes((149,len(PACKETS)) + PACKETS)
SIZE = 14

def decode(raw):
    if len(raw) != SIZE:
        raise RuntimeError('Incomplete OI snapshot: {} of {} bytes'.format(len(raw),SIZE))
    v=struct.unpack('>6BHHhh',raw)
    if v[0] not in (0,1,2,3) or any(c not in (0,1) for c in v[2:6]) or any(abs(c)>500 for c in v[8:]):
        raise RuntimeError('Invalid OI snapshot fields')
    return {'mode':v[0],'bump_drop':v[1],'cliffs':tuple(v[2:6]),
            'counts':(v[6],v[7]),'requested':(v[9],v[8])}

def require_safe(snapshot, mode):
    if snapshot['mode'] != mode:
        raise RuntimeError('Unexpected operating mode')
    if snapshot['bump_drop']:
        raise RuntimeError('Bumper or wheel-drop asserted')
    if any(snapshot['cliffs']):
        raise RuntimeError('Cliff sensor asserted')
    return snapshot
