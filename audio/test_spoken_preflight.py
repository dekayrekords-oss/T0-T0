import contextlib
import io
import unittest
from unittest.mock import Mock, patch

import companion_listener as listener
from listener_chat import DashboardChat


class PreflightTests(unittest.TestCase):
    def api(self, *states, prepare=True):
        values = {
            'prepared': dict(ready=True,state='prepared',diagnostics=None,motion_enabled=False),
            'unknown': dict(ready=False,state='unavailable',diagnostics=None,motion_enabled=False),
            'cold': dict(ready=False,state='prepare_required',motion_enabled=False,
                         diagnostics=dict(schema='spoken-availability-v1',reason='preparation_required',
                             phase='status',inference_state='not_started',http_status=503,quarantined=False)),
        }
        api = DashboardChat(spoken=True)
        api.availability = Mock(side_effect=[values[x] for x in states])
        api.prepare = Mock(return_value=prepare)
        return api

    def test_spoken_flag_without_listen_is_inert(self):
        with patch.object(listener,'DashboardChat') as chat,patch.object(listener,'M1ACapture') as capture, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(listener.main(['--spoken-backend']),0)
        chat.assert_not_called();capture.assert_not_called()

    def test_existing_owner_checked_before_readiness_or_capture(self):
        with patch.object(listener,'existing_input_owners',return_value=['owner']), \
             patch.object(listener,'DashboardChat') as chat,patch.object(listener,'M1ACapture') as capture, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(listener.main(['--listen','--spoken-backend']),2)
        chat.assert_not_called();capture.assert_not_called()

    def test_cold_backend_does_not_construct_capture_asr_or_voice(self):
        api=self.api('cold',prepare=False)
        with patch.object(listener,'existing_input_owners',return_value=[]), \
             patch.object(listener.os,'open',return_value=7),patch.object(listener.os,'close') as close, \
             patch.object(listener.fcntl,'flock'),patch.object(listener.signal,'signal'), \
             patch.object(listener,'DashboardChat',return_value=api) as chat, \
             patch.object(listener,'M1ACapture') as capture,patch.object(listener,'WhistlePrivateWorker') as asr, \
             patch.object(listener,'VoiceOutput') as voice,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(listener.main(['--listen','--spoken-backend']),2)
        chat.assert_called_once_with(spoken=True)
        api.prepare.assert_called_once_with()
        capture.assert_not_called();asr.assert_not_called();voice.assert_not_called();close.assert_called_once_with(7)

    def run_host(self, api, *, steps=None, stopped=None):
        host=Mock(); order=[]
        host.transcriber.start.side_effect=lambda:order.append('asr_before_pcm')
        outcomes=iter(steps or [{'state':'ignored','played':False}])
        def step():
            order.append('capture')
            outcome=next(outcomes)
            if isinstance(outcome,Exception): raise outcome
            return outcome
        host.step.side_effect=step
        event=Mock();event.is_set.side_effect=stopped or (lambda:False)
        with patch.object(listener,'existing_input_owners',return_value=[]), \
             patch.object(listener.os,'open',return_value=7),patch.object(listener.os,'close'), \
             patch.object(listener.fcntl,'flock'),patch.object(listener.signal,'signal'), \
             patch.object(listener,'DashboardChat',return_value=api), \
             patch.object(listener,'M1ACapture'),patch.object(listener,'WhistlePrivateWorker'), \
             patch.object(listener,'VoiceOutput'),patch.object(listener,'NoMotionListener',return_value=host), \
             patch.object(listener.threading,'Event',return_value=event),contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(listener.main(['--listen','--spoken-backend','--cycles',str(len(steps or [1]))]),0)
        return host,order

    def test_explicit_initial_prepare_before_asr_capture(self):
        api=self.api('cold','prepared')
        host,order=self.run_host(api)
        api.prepare.assert_called_once_with()
        self.assertEqual(order,['asr_before_pcm','capture']);host.close.assert_called_once_with()

    def test_idle_refresh_failure_skips_capture_and_asr(self):
        api=self.api('prepared','unknown')
        host,order=self.run_host(api)
        self.assertEqual(order,[]);host.step.assert_not_called();host.transcriber.close.assert_called_once_with()
        api.prepare.assert_not_called()

    def test_asr_restarts_before_next_capture_after_failed_turn(self):
        api=self.api('prepared','prepared','prepared')
        host,order=self.run_host(api,steps=[RuntimeError('synthetic'),{'state':'ignored'}])
        self.assertEqual(order,['asr_before_pcm','capture','asr_before_pcm','capture'])
        host.transcriber.close.assert_called_once_with();api.prepare.assert_not_called()

    def test_stop_during_preparation_does_not_capture(self):
        api=self.api('prepared','prepared')
        host,order=self.run_host(api,stopped=[False,True])
        self.assertEqual(order,['asr_before_pcm']);host.step.assert_not_called()


if __name__=='__main__':unittest.main()
