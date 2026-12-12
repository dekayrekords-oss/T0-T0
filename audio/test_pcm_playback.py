import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
from unittest.mock import Mock, patch
import unittest

import pcm_playback as playback
from playback_lease import PlaybackLease, PlaybackLeaseError
import toto_audio_io as aio
import voice_output


class PCMPlaybackTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name).resolve()/'speaker.lock'
        self.pcm=bytes(4800)

    def completed(self):
        p=Mock();p.poll.return_value=0;p.returncode=0
        return p

    def available(self):
        probe=PlaybackLease(self.path)
        self.assertTrue(probe.acquire());probe.release()

    def test_constructor_and_precancel_are_inert(self):
        event=threading.Event();event.set()
        with patch.object(playback,'PlaybackLease',wraps=PlaybackLease) as lease, \
             patch.object(playback.tempfile,'TemporaryDirectory') as directory, \
             patch.object(playback.subprocess,'Popen') as launch:
            job=playback.OwnedPCM(self.path)
            with self.assertRaises(playback.PCMPlaybackError):
                job.start(self.pcm,device=aio.DEFAULT_ALSA_DEV,cancel_event=event)
        self.assertFalse(self.path.exists());directory.assert_not_called();launch.assert_not_called()

    def test_invalid_pcm_device_timeout_rejected_before_filesystem(self):
        changes=[dict(pcm=b''),dict(pcm=b'x'),dict(pcm=bytearray(2)),
                 dict(pcm=bytes(48000*2*30+2)),dict(device='default'),
                 dict(timeout_s=True),dict(timeout_s=float('nan')),dict(timeout_s=36)]
        with patch.object(playback.subprocess,'Popen') as launch:
            for change in changes:
                options=dict(pcm=self.pcm,device=aio.DEFAULT_ALSA_DEV,timeout_s=1)
                options.update(change)
                with self.subTest(change=list(change)),self.assertRaises(ValueError):
                    playback.OwnedPCM(self.path).start(**options)
        launch.assert_not_called();self.assertFalse(self.path.exists())

    def test_busy_lease_never_creates_file_launches_or_touches_services(self):
        held=PlaybackLease(self.path);self.assertTrue(held.acquire())
        try:
            with patch.object(playback.tempfile,'TemporaryDirectory') as directory, \
                 patch.object(playback.subprocess,'Popen') as launch, \
                 patch.object(aio.subprocess,'run') as admin:
                with self.assertRaises(playback.PCMPlaybackError):
                    aio.TotoAudioController(playback_lease_path=self.path).play_pcm_mono(self.pcm)
            directory.assert_not_called();launch.assert_not_called();admin.assert_not_called()
        finally:held.release()

    def test_exact_single_player_private_file_and_fd_cleanup(self):
        seen=[]
        def launch(argv,**kwargs):
            file=Path(argv[-1]);seen.append(file)
            self.assertEqual(argv[:4],['aplay','-q','-D',aio.DEFAULT_ALSA_DEV])
            self.assertEqual(file.read_bytes(),self.pcm)
            self.assertEqual(stat.S_IMODE(file.stat().st_mode),0o600)
            self.assertEqual(stat.S_IMODE(file.parent.stat().st_mode),0o700)
            self.assertEqual(kwargs['stdin'],subprocess.DEVNULL)
            self.assertTrue(kwargs['start_new_session'])
            fd,=kwargs['pass_fds']
            self.assertEqual(os.fstat(fd).st_ino,self.path.stat().st_ino)
            self.assertFalse(os.get_inheritable(fd))
            self.assertFalse(PlaybackLease(self.path).acquire())
            return self.completed()
        with patch.object(playback.subprocess,'Popen',side_effect=launch) as player:
            job=playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV)
            fd,=job.lease.pass_fds
            self.assertTrue(job.wait())
        player.assert_called_once();self.assertFalse(seen[0].exists())
        self.assertRaises(OSError,os.fstat,fd);self.available()

    def test_launch_error_is_not_retried_and_releases_lease(self):
        with patch.object(playback.subprocess,'Popen',side_effect=OSError('synthetic')) as launch:
            with self.assertRaises(OSError):
                playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV)
        launch.assert_called_once();self.available()

    def test_missing_private_runtime_parent_fails_without_player(self):
        missing=Path(self.tmp.name)/'not-provisioned'/'playback.lock'
        with patch.object(playback.subprocess,'Popen') as launch:
            with self.assertRaises((PlaybackLeaseError,OSError)):
                aio.TotoAudioController(playback_lease_path=missing).play_pcm_mono(self.pcm)
        launch.assert_not_called();self.assertFalse(missing.parent.exists());self.available()

    def test_launch_crossing_deadline_fails_even_if_child_already_exited(self):
        clock=[100.0]
        def launch(*args,**kwargs):
            clock[0]=102.0
            return self.completed()
        with patch.object(playback.time,'monotonic',side_effect=lambda:clock[0]), \
             patch.object(playback.subprocess,'Popen',side_effect=launch) as player:
            with self.assertRaises(playback.PCMPlaybackError):
                playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV,timeout_s=1)
        player.assert_called_once();self.available()

    def test_completed_player_after_deadline_cannot_report_success(self):
        with patch.object(playback.subprocess,'Popen',return_value=self.completed()):
            job=playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV)
            job._deadline=-1
            with self.assertRaises(playback.PCMPlaybackError):job.wait()
        self.available()

    def test_two_waiters_have_one_cleanup_owner(self):
        entered=threading.Event();release=threading.Event();results=[]
        proc=self.completed();proc.poll.return_value=None
        def wait(timeout):
            entered.set()
            if not release.wait(1):raise RuntimeError('test barrier timed out')
            proc.poll.return_value=0
        proc.wait.side_effect=wait
        with patch.object(playback.subprocess,'Popen',return_value=proc):
            job=playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV)
            owner=threading.Thread(target=lambda:results.append(job.wait()))
            owner.start()
            try:
                self.assertTrue(entered.wait(1))
                with self.assertRaisesRegex(playback.PCMPlaybackError,'waiter'):job.wait()
                self.assertFalse(PlaybackLease(self.path).acquire())
            finally:
                release.set();owner.join(2)
            self.assertFalse(owner.is_alive());self.assertEqual(results,[True])
            with self.assertRaisesRegex(playback.PCMPlaybackError,'waiter'):job.wait()
        self.available()

    def test_player_failure_does_not_takeover_or_retry(self):
        proc=self.completed();proc.returncode=1
        with patch.object(playback.subprocess,'Popen',return_value=proc) as launch, \
             patch.object(aio.subprocess,'run') as admin:
            with self.assertRaises(playback.PCMPlaybackError):
                aio.TotoAudioController(playback_lease_path=self.path).play_pcm_mono(self.pcm)
        launch.assert_called_once();admin.assert_not_called();self.available()

    def test_cancel_stops_only_owned_player_and_releases(self):
        event=threading.Event();proc=self.completed();proc.poll.return_value=None
        with patch.object(playback.subprocess,'Popen',return_value=proc), \
             patch.object(playback,'_stop',side_effect=lambda p:p.poll.configure_mock(return_value=0)) as stop:
            job=playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV,cancel_event=event)
            event.set()
            with self.assertRaises(playback.PCMPlaybackError):job.wait()
        stop.assert_called_once_with(proc);self.available()

    def test_timeout_stops_owned_player_without_retry(self):
        proc=self.completed();proc.poll.return_value=None
        proc.wait.side_effect=subprocess.TimeoutExpired('synthetic',.01)
        with patch.object(playback.subprocess,'Popen',return_value=proc), \
             patch.object(playback,'_stop',side_effect=lambda p:p.poll.configure_mock(return_value=0)) as stop:
            job=playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV,timeout_s=.01)
            with self.assertRaises(playback.PCMPlaybackError):job.wait()
        stop.assert_called_once_with(proc);self.available()

    def test_real_child_receives_descriptor_without_audio(self):
        real_launch=subprocess.Popen
        children=[]
        def launch(argv,**kwargs):
            fd,=kwargs['pass_fds']
            code='import os,sys,time; os.fstat(int(sys.argv[1])); time.sleep(.03)'
            p=real_launch([sys.executable,'-c',code,str(fd)],**kwargs);children.append(p);return p
        try:
            with patch.object(playback.subprocess,'Popen',side_effect=launch):
                job=playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV)
                self.assertFalse(PlaybackLease(self.path).acquire());self.assertTrue(job.wait())
            self.assertEqual(children[0].returncode,0);self.available()
        finally:
            for child in children:
                if child.poll() is None:child.kill();child.wait(timeout=2)

    def test_async_navigation_cue_retained_exclusive_cancelled_and_reaped(self):
        proc=self.completed();proc.poll.return_value=None
        proc.wait.side_effect=lambda timeout: threading.Event().wait(timeout)
        ctl=aio.TotoAudioController(playback_lease_path=self.path)
        with patch.object(playback.subprocess,'Popen',return_value=proc) as launch, \
             patch.object(playback,'_stop',side_effect=lambda p:p.poll.configure_mock(return_value=0)) as stop:
            try:
                self.assertTrue(ctl.play_motif_async('drive'))
                self.assertFalse(ctl.play_motif_async('obstacle'))
                self.assertFalse(PlaybackLease(self.path).acquire())
                self.assertTrue(ctl.close_playback())
                self.assertEqual(ctl._jobs,set())
            finally:ctl.close_playback()
        launch.assert_called_once();stop.assert_called_once_with(proc);self.available()

    def test_async_thread_setup_failure_reaps_launched_child(self):
        proc=self.completed();proc.poll.return_value=None
        ctl=aio.TotoAudioController(playback_lease_path=self.path)
        with patch.object(playback.subprocess,'Popen',return_value=proc), \
             patch.object(aio.threading,'Thread',side_effect=RuntimeError('synthetic')), \
             patch.object(playback,'_stop',side_effect=lambda p:p.poll.configure_mock(return_value=0)) as stop:
            self.assertFalse(ctl.play_motif_async('drive'))
        stop.assert_called_once_with(proc);self.assertEqual(ctl._jobs,set());self.available()

    def test_close_serializes_with_launch_and_permanently_closes_async_admission(self):
        entered=threading.Event();release=threading.Event();closed=threading.Event()
        results=[];close_results=[]
        proc=self.completed();proc.poll.return_value=None
        proc.wait.side_effect=lambda timeout: threading.Event().wait(timeout)
        ctl=aio.TotoAudioController(playback_lease_path=self.path)
        def launch(*args,**kwargs):
            entered.set()
            if not release.wait(1):raise RuntimeError('test barrier timed out')
            return proc
        def close():
            close_results.append(ctl.close_playback());closed.set()
        with patch.object(playback.subprocess,'Popen',side_effect=launch) as player, \
             patch.object(playback,'_stop',side_effect=lambda p:p.poll.configure_mock(return_value=0)):
            producer=threading.Thread(target=lambda:results.append(ctl.play_motif_async('drive')))
            producer.start();self.assertTrue(entered.wait(1))
            closer=threading.Thread(target=close);closer.start()
            try:
                self.assertFalse(closed.wait(.03))
            finally:
                release.set();producer.join(2);closer.join(2)
            self.assertFalse(producer.is_alive());self.assertFalse(closer.is_alive())
            self.assertEqual(results,[True]);self.assertEqual(close_results,[True])
            self.assertFalse(ctl.play_motif_async('obstacle'));self.assertEqual(ctl._jobs,set())
        player.assert_called_once();self.available()

    def test_pcm_owner_excludes_guarded_voice_renderer(self):
        with patch.object(playback.subprocess,'Popen',return_value=self.completed()):
            job=playback.OwnedPCM(self.path).start(self.pcm,device=aio.DEFAULT_ALSA_DEV)
            try:
                with patch.object(voice_output,'render_wav') as render:
                    voice=voice_output.VoiceOutput(python_path='/x',renderer_path='/y',model_path='/z',
                        sink='alsa:plughw:CARD=M1A,DEV=0',playback_lease_path=self.path)
                    with self.assertRaises(voice_output.VoiceOutputError):
                        voice.respond('hello',mode='english',quiet=False)
                render.assert_not_called()
            finally:job.wait()

    def test_legacy_speech_forwards_same_required_lease(self):
        ctl=aio.TotoAudioController(playback_lease_path=self.path)
        with patch.object(voice_output,'VoiceOutput') as voice:
            ctl.speak_text('hello',mode='english')
            self.assertEqual(voice.call_args.kwargs['playback_lease_path'],self.path)
        with self.assertRaises(PlaybackLeaseError):aio.TotoAudioController(playback_lease_path=None)

    def test_capture_failure_is_single_attempt_no_mixer_or_service_takeover(self):
        ctl=aio.TotoAudioController(playback_lease_path=self.path)
        with patch.object(aio.subprocess,'run',side_effect=subprocess.CalledProcessError(1,'arecord')) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                ctl.record_microphone(update_eye=False,wav_16k_out=None)
        run.assert_called_once();self.assertEqual(run.call_args.args[0][0],'arecord')


if __name__=='__main__':unittest.main()
