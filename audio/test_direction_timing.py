from unittest.mock import Mock, patch
import pytest
from speech_capture import capture_utterance


class RejectGate:
    wake_recovery=True
    pending=False
    def feed(self,*args):return False
    def metadata(self):return {'speaker_verified':False}


@pytest.mark.parametrize('gate',[None,RejectGate()])
def test_capture_returns_real_utterance_bounds_for_direction(gate):
    frames=[b'\0\0'*960]*10+[b'\1\0'*960]*40+[b'\0\0'*960]*35
    clock=[100.0]
    def read(*args):
        clock[0]+=.02
        return frames.pop(0)
    process=Mock();process.poll.return_value=None
    with patch('speech_capture._vad'),patch('speech_capture.subprocess.Popen',return_value=process),\
         patch('speech_capture.select.select',return_value=([process.stdout],[],[])),\
         patch('speech_capture.os.read',side_effect=read),\
         patch('speech_capture.time.monotonic',side_effect=lambda:clock[0]),\
         patch('speech_capture.voiced_frame',side_effect=lambda frame,*args:frame[0]==1):
        pcm,stats=capture_utterance('fake',frame_gate=gate)
    assert stats['speech_detected']
    assert stats['speech_started_monotonic']==pytest.approx(100.2)
    assert stats['speech_ended_monotonic']==pytest.approx(101.)
    assert stats['speech_voiced_intervals_monotonic'] == [[pytest.approx(100.2), pytest.approx(101.0)]]
    assert stats.get('wake_recovery',False)==bool(gate)
    assert len(pcm)>0
    process.terminate.assert_called_once()


def test_intervals_preserve_internal_unvoiced_gap():
    # Two voiced runs separated by one VAD-silent frame must remain distinct;
    # first/last bounds alone would incorrectly make this one continuous run.
    frames = [b'\1\0' * 960] * 4 + [b'\0\0' * 960] + [b'\1\0' * 960] * 4 + [b'\0\0' * 960] * 30
    clock = [200.0]
    def read(*args):
        clock[0] += .02
        return frames.pop(0)
    process = Mock(); process.poll.return_value = None
    with patch('speech_capture._vad'), patch('speech_capture.subprocess.Popen', return_value=process), \
         patch('speech_capture.select.select', return_value=([process.stdout], [], [])), \
         patch('speech_capture.os.read', side_effect=read), \
         patch('speech_capture.time.monotonic', side_effect=lambda: clock[0]), \
         patch('speech_capture.voiced_frame', side_effect=lambda frame, *args: frame[0] == 1):
        _, stats = capture_utterance('fake', start_votes=1, vote_window=1)
    assert stats['speech_detected']
    assert len(stats['speech_voiced_intervals_monotonic']) == 2
    assert stats['speech_voiced_intervals_monotonic'][0][1] < stats['speech_voiced_intervals_monotonic'][1][0]


def test_missing_voice_has_empty_intervals():
    frames = [b'\0\0' * 960] * 30
    process = Mock(); process.poll.return_value = None
    with patch('speech_capture._vad'), patch('speech_capture.subprocess.Popen', return_value=process), \
         patch('speech_capture.select.select', return_value=([process.stdout], [], [])), \
         patch('speech_capture.os.read', side_effect=lambda *args: frames.pop(0)), \
         patch('speech_capture.time.monotonic', return_value=300.0), \
         patch('speech_capture.voiced_frame', return_value=False):
        _, stats = capture_utterance('fake', start_timeout=.2)
    assert stats['speech_voiced_intervals_monotonic'] == []


def test_batched_jittered_reads_use_sample_clock_and_preserve_gap():
    # arecord may return arbitrary byte batches (and the read completion time
    # may jitter). Timestamps must follow captured samples, not read timing.
    frames = ([b'\1\0' * 960] * 4 + [b'\0\0' * 960] +
              [b'\1\0' * 960] * 4 + [b'\0\0' * 960] * 30)
    stream = b''.join(frames)
    chunks = []
    sizes = iter([1024, 512, 2048, 1536, 4096, 768, 3072])
    while stream:
        size = next(sizes, 2048)
        chunks.append(stream[:size])
        stream = stream[size:]
    clock = [400.0]
    def read(*args):
        clock[0] += .003 if len(chunks) % 2 else .041
        return chunks.pop(0)
    process = Mock(); process.poll.return_value = None
    with patch('speech_capture._vad'), patch('speech_capture.subprocess.Popen', return_value=process), \
         patch('speech_capture.select.select', return_value=([process.stdout], [], [])), \
         patch('speech_capture.os.read', side_effect=read), \
         patch('speech_capture.time.monotonic', side_effect=lambda: clock[0]), \
         patch('speech_capture.voiced_frame', side_effect=lambda frame, *args: frame[0] == 1):
        _, stats = capture_utterance('fake', start_votes=1, vote_window=1)
    intervals = stats['speech_voiced_intervals_monotonic']
    assert len(intervals) == 2
    assert intervals[0][1] - intervals[0][0] == pytest.approx(.08, abs=1e-6)
    assert intervals[1][1] - intervals[1][0] == pytest.approx(.08, abs=1e-6)
    assert intervals[1][0] - intervals[0][1] == pytest.approx(.02, abs=1e-6)
    assert stats['speech_started_monotonic'] == pytest.approx(intervals[0][0], abs=1e-6)
    assert stats['speech_ended_monotonic'] == pytest.approx(intervals[1][1], abs=1e-6)
