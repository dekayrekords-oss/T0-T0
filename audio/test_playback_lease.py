import fcntl, os, select, stat, subprocess, sys, tempfile, textwrap, time, unittest
import threading
from pathlib import Path
from threading import Event
from unittest.mock import patch
from playback_lease import PlaybackLease, PlaybackLeaseError

class PlaybackLeaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(os.path.realpath(self.tmp.name)); os.chmod(self.root,0o700); self.path=self.root/'speaker.lock'
    def tearDown(self): self.tmp.cleanup()
    def test_acquire_release_preserves_inode_and_fd_closes(self):
        l=PlaybackLease(self.path); self.assertTrue(l.acquire()); fd=l.pass_fds[0]; ino=os.stat(self.path).st_ino; self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode),0o600); l.release(); self.assertEqual(os.stat(self.path).st_ino,ino); self.assertRaises(OSError,os.fstat,fd)
    def test_deadline_validation_and_past_deadline(self):
        for value in (True,False,float('nan'),float('inf'),float('-inf'),-1):
            with self.subTest(value=value): self.assertRaises(PlaybackLeaseError,PlaybackLease(self.path).acquire,deadline=value)
        self.assertFalse(PlaybackLease(self.path).acquire(deadline=max(0.0, time.monotonic()-0.001)))
    def test_precancel_does_not_touch_filesystem(self):
        e=Event(); e.set()
        with patch('playback_lease._parent_fd') as p: self.assertFalse(PlaybackLease(self.path).acquire(cancel_event=e)); p.assert_not_called()
    def test_busy_is_single_nonblocking_attempt(self):
        a=PlaybackLease(self.path); self.assertTrue(a.acquire())
        try:
            started=time.monotonic(); self.assertFalse(PlaybackLease(self.path).acquire()); self.assertLess(time.monotonic()-started,.2)
        finally: a.release()
    def test_post_lock_cancel_releases_fd(self):
        e=Event(); real=fcntl.flock
        def lock(fd,op):
            r=real(fd,op)
            if op & fcntl.LOCK_EX: e.set()
            return r
        with patch('playback_lease.fcntl.flock',side_effect=lock): self.assertFalse(PlaybackLease(self.path).acquire(cancel_event=e))
        probe=PlaybackLease(self.path)
        self.assertTrue(probe.acquire());probe.release()

    def test_same_instance_concurrent_admission_one_wins_then_reacquires(self):
        lease = PlaybackLease(self.path)
        opened, finish, released = Event(), Event(), Event()
        results, errors, descriptors = [], [], []
        original=lease._open_checked
        def pause_open(parent):
            fd=original(parent);descriptors.append(fd);opened.set()
            if not finish.wait(2):
                os.close(fd)
                raise RuntimeError('test handshake timeout')
            return fd
        def attempt():
            try: results.append(lease.acquire())
            except Exception as error: errors.append(type(error).__name__)
        def release():
            try: lease.release();released.set()
            except Exception as error: errors.append(type(error).__name__)
        first, second, releaser = (threading.Thread(target=fn) for fn in (attempt,attempt,release))
        started=[]
        with patch.object(lease,'_open_checked',side_effect=pause_open):
            try:
                first.start();started.append(first)
                self.assertTrue(opened.wait(2))
                second.start();started.append(second);second.join(timeout=2)
                self.assertFalse(second.is_alive())
                releaser.start();started.append(releaser)
                self.assertFalse(released.wait(.02))
            finally:
                finish.set()
                for thread in started: thread.join(timeout=2)
                lease.release()
        self.assertFalse(any(thread.is_alive() for thread in started))
        self.assertEqual(errors,[])
        self.assertEqual(sorted(results), [False, True])
        self.assertTrue(released.is_set())
        self.assertEqual(len(descriptors),1)
        self.assertRaises(OSError,os.fstat,descriptors[0])
        self.assertTrue(lease.acquire())
        lease.release()
    def test_symlink_fifo_hardlink_and_unsafe_parent_rejected(self):
        link=self.root/'link'; link.symlink_to(self.root,target_is_directory=True); self.assertRaises(PlaybackLeaseError,PlaybackLease(link/'x').acquire)
        fifo=self.root/'fifo'; os.mkfifo(fifo,0o600); self.assertRaises(PlaybackLeaseError,PlaybackLease(fifo).acquire)
        self.path.write_text('',encoding='ascii'); os.chmod(self.path,0o600); os.link(self.path,self.root/'hard'); self.assertRaises(PlaybackLeaseError,PlaybackLease(self.path).acquire)
        os.chmod(self.root,0o755); self.assertRaises(PlaybackLeaseError,PlaybackLease(self.root/'new').acquire)
    def test_parent_symlink_replacement_after_constructor(self):
        old=self.root/'parent'; old.mkdir(); os.chmod(old,0o700); l=PlaybackLease(old/'lock'); moved=self.root/'moved'; old.rename(moved); old.symlink_to(moved,target_is_directory=True); self.assertRaises(PlaybackLeaseError,l.acquire)

    def test_parent_replaced_between_directory_walks_is_rejected(self):
        parent = self.root / 'race-parent'; parent.mkdir(); os.chmod(parent, 0o700)
        path = parent / 'lock'; lease = PlaybackLease(path)
        import playback_lease
        original = playback_lease._parent_fd
        calls = [0]
        def walk_then_replace(candidate):
            calls[0] += 1
            fd = original(candidate)
            if calls[0] == 1:
                moved = self.root / 'race-moved'; parent.rename(moved)
                parent.mkdir(); os.chmod(parent, 0o700)
            return fd
        with patch('playback_lease._parent_fd', side_effect=walk_then_replace):
            with self.assertRaises(PlaybackLeaseError): lease.acquire()
        self.assertGreaterEqual(calls[0], 2)

    def test_final_leaf_symlink_rejected_at_acquire(self):
        lease = PlaybackLease(self.path)
        target = self.root / 'target'; target.write_text('', encoding='ascii'); os.chmod(target, 0o600)
        self.path.symlink_to(target)
        with self.assertRaises(PlaybackLeaseError): lease.acquire()
    def test_cloexec(self):
        l=PlaybackLease(self.path); self.assertTrue(l.acquire())
        try: self.assertTrue(fcntl.fcntl(l.pass_fds[0],fcntl.F_GETFD)&fcntl.FD_CLOEXEC)
        finally: l.release()
    def _child(self,code):
        return subprocess.Popen([sys.executable,'-c',textwrap.dedent(code),str(self.path)],env=dict(os.environ,PYTHONPATH=str(Path(__file__).parent)),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    def _line(self,p):
        ready,_,_=select.select([p.stdout],[],[],2); self.assertTrue(ready,'child handshake timed out'); return p.stdout.readline().strip()
    def test_separate_process_exclusion_and_owner_death(self):
        h=self._child('''import sys,time\nfrom playback_lease import PlaybackLease\nl=PlaybackLease(sys.argv[1]); print(l.acquire(),flush=True); time.sleep(30)'''); c=r=None
        c = r = None
        try:
            self.assertEqual(self._line(h),'True'); c=self._child('''import sys\nfrom playback_lease import PlaybackLease\nprint(PlaybackLease(sys.argv[1]).acquire(),flush=True)'''); self.assertEqual(self._line(c),'False'); h.kill(); h.wait(timeout=2); r=self._child('''import sys\nfrom playback_lease import PlaybackLease\nl=PlaybackLease(sys.argv[1]); print(l.acquire(),flush=True); l.release()'''); self.assertEqual(self._line(r),'True')
        finally:
            for p in (h,c,r):
                if p and p.poll() is None: p.kill(); p.wait()
                if p: p.stdout.close(); p.stderr.close()
    def test_fixed_player_inheritance_keeps_lease_after_parent_death(self):
        h=self._child('''import subprocess,sys,time\nfrom playback_lease import PlaybackLease\nl=PlaybackLease(sys.argv[1]); assert l.acquire()\nc=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],pass_fds=l.pass_fds)\nprint(c.pid,flush=True)''')
        c = r = None
        try:
            pid=int(self._line(h)); h.wait(timeout=2); c=self._child('''import sys\nfrom playback_lease import PlaybackLease\nprint(PlaybackLease(sys.argv[1]).acquire(),flush=True)'''); self.assertEqual(self._line(c),'False'); c.kill(); c.wait(); os.kill(pid,9); r=self._child('''import sys\nfrom playback_lease import PlaybackLease\nl=PlaybackLease(sys.argv[1]); print(l.acquire(),flush=True); l.release()'''); self.assertEqual(self._line(r),'True'); r.kill(); r.wait()
        finally:
            if h.poll() is None: h.kill(); h.wait()
            h.stdout.close(); h.stderr.close()
            for p in (c, r):
                if p is not None:
                    if p.poll() is None: p.kill(); p.wait()
                    p.stdout.close(); p.stderr.close()
    
if __name__=='__main__': unittest.main()
