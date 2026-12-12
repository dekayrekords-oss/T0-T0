import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

try:
    from . import listener_owner_state as observer
    from .listener_owner_state import observe, same_identity
except ImportError:
    import listener_owner_state as observer
    from listener_owner_state import observe, same_identity

BOOT = "d2177636-a821-42f1-874d-343a65572a00"
CONTROL = "/system.slice/toto-listener.service"

class OwnerStateFixtures(unittest.TestCase):
    def fixture(self, pids=(11, 12), starts=None, events="populated 1\n"):
        td = TemporaryDirectory(); root = Path(td.name).resolve()
        proc, cg = root / "proc", root / "cg"; group = cg / CONTROL.lstrip("/")
        (proc / "sys/kernel/random").mkdir(parents=True); (proc / "1").mkdir(); group.mkdir(parents=True)
        (proc / "sys/kernel/random/boot_id").write_text(BOOT + "\n"); (proc / "1/cgroup").write_text("0::/init.scope\n")
        starts = starts or {pid: 40 + i for i, pid in enumerate(pids)}
        for pid in pids:
            d = proc / str(pid); d.mkdir(); d.joinpath("stat").write_text(f"{pid} (listener) S " + " ".join(["0"] * 18) + f" {starts[pid]} 0\n")
        group.joinpath("cgroup.procs").write_text("\n".join(map(str, pids)) + ("\n" if pids else "")); group.joinpath("cgroup.events").write_text(events)
        props = {"InvocationID": "0123456789abcdef0123456789abcdef", "MainPID": str(pids[0] if pids else 0), "NRestarts": "0", "ActiveState": "active", "ControlGroup": CONTROL}
        return td, proc, cg, props

    def test_valid_nested_membership_and_identity(self):
        td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup)
        child = cg / CONTROL.lstrip("/") / "child"; child.mkdir(); child.joinpath("cgroup.procs").write_text("13\n"); child.joinpath("cgroup.events").write_text("populated 1\n")
        d = proc / "13"; d.mkdir(); d.joinpath("stat").write_text("13 (child) S " + " ".join(["0"] * 18) + " 45 0\n")
        calls = []; s = observe(proc_root=proc, cgroup_root=cg, show=lambda *args: calls.append(args) or props, clock=lambda: 1.0)
        self.assertTrue(s.cgroup_valid); self.assertEqual([m.pid for m in s.members], [11, 12, 13]); self.assertFalse(s.owner_release_proof); self.assertGreaterEqual(len(calls), 1)

    def test_empty_cgroup_is_valid_but_not_proof(self):
        td, proc, cg, props = self.fixture(pids=(), events="populated 0\n"); self.addCleanup(td.cleanup)
        s = observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, clock=lambda: 1.0)
        self.assertTrue(s.cgroup_valid); self.assertFalse(s.owner_release_proof); self.assertEqual(s.members, ())

    def test_malformed_membership_and_events_uncertain(self):
        for text in ("11\nnope\n", "11\n11\n", "0\n"):
            td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup); (cg / CONTROL.lstrip("/") / "cgroup.procs").write_text(text)
            self.assertFalse(observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, clock=lambda: 1.0).cgroup_valid)
        td, proc, cg, props = self.fixture(events="populated 1\npopulated 0\n"); self.addCleanup(td.cleanup)
        self.assertFalse(observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, clock=lambda: 1.0).cgroup_valid)

    def test_identity_drifts_on_boot_invocation_restart_or_start_ticks(self):
        td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup); base = observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, clock=lambda: 1.0)
        for key, value in (("InvocationID", "fedcba9876543210fedcba9876543210"), ("NRestarts", "1")):
            props[key] = value; self.assertFalse(same_identity(base, observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, clock=lambda: 1.0)))
        (proc / "sys/kernel/random/boot_id").write_text("00000000-0000-0000-0000-000000000000\n"); self.assertFalse(same_identity(base, observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, clock=lambda: 1.0)))

    def test_v1_and_bad_control_group_rejected(self):
        td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup); (proc / "1/cgroup").write_text("1:name=systemd:/\n")
        self.assertFalse(observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, clock=lambda: 1.0).cgroup_valid); (proc / "1/cgroup").write_text("0::/init.scope\n"); props["ControlGroup"] = "/wrong"
        self.assertFalse(observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, clock=lambda: 1.0).cgroup_valid)

    def observe(self, proc, cg, props, **kw):
        return observe(proc_root=proc, cgroup_root=cg, show=lambda *_: props, **kw)

    def test_missing_or_unreadable_pid_never_becomes_empty_proof(self):
        for failure in ('missing', 'unreadable'):
            td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup)
            if failure == 'missing': (proc/'12/stat').unlink()
            else: (proc/'12/stat').unlink(); (proc/'12/stat').mkdir()
            self.assertFalse(self.observe(proc,cg,props).cgroup_valid)

    def test_pid_reuse_and_membership_drift_within_observation(self):
        for change in ('pid_reuse', 'member_disappears', 'populated'):
            td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup)
            original, calls = observer._members, []
            def sample(*args):
                result = original(*args); calls.append(1)
                if len(calls) == 1:
                    if change == 'pid_reuse':
                        (proc/'12/stat').write_text('12 (new) S ' + ' '.join(['0']*18) + ' 99 0\n')
                    elif change == 'member_disappears':
                        (cg/CONTROL.lstrip('/')/'cgroup.procs').write_text('11\n')
                    else:
                        (cg/CONTROL.lstrip('/')/'cgroup.events').write_text('populated 0\n')
                return result
            with self.subTest(change=change), patch.object(observer,'_members',side_effect=sample):
                self.assertFalse(self.observe(proc,cg,props).cgroup_valid)

    def test_metadata_and_boot_drift_inside_bracket_rejected(self):
        for change in ('InvocationID','NRestarts','MainPID','ActiveState','boot'):
            td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup)
            calls = []
            def show(*args):
                calls.append(args)
                if len(calls) == 2:
                    if change == 'boot': (proc/'sys/kernel/random/boot_id').write_text('00000000-0000-0000-0000-000000000000\n')
                    else: props[change] = {'InvocationID':'f'*32,'NRestarts':'1','MainPID':'12','ActiveState':'deactivating'}[change]
                return props
            with self.subTest(change=change):
                self.assertFalse(observe(proc_root=proc,cgroup_root=cg,show=show).cgroup_valid)

    def test_clock_uncertainty_fails_closed(self):
        for times in ((float('nan'),),(True,),(float('inf'),),(-1,), (2,1),(1,10),(1,float('nan'))):
            td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup)
            clock = iter(times)
            with self.subTest(times=times):
                self.assertFalse(self.observe(proc,cg,props,clock=lambda:next(clock)).cgroup_valid)

    def test_links_at_any_boundary_are_rejected(self):
        for location in ('root','ancestor','group','file','proc','child'):
            td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup)
            group = cg/CONTROL.lstrip('/')
            if location == 'root': target=cg; alias=cg.parent/'cg-link'; alias.symlink_to(target); cg=alias
            elif location == 'ancestor': target=cg/'system.slice'; target.rename(cg/'saved'); target.symlink_to(cg/'saved')
            elif location == 'group': group.rename(group.parent/'saved'); group.symlink_to(group.parent/'saved')
            elif location == 'file': target=group/'cgroup.procs'; target.rename(group/'saved'); target.symlink_to(group/'saved')
            elif location == 'proc': target=proc/'12'; target.rename(proc/'saved'); target.symlink_to(proc/'saved')
            else: (group/'child').symlink_to(group)
            with self.subTest(location=location):
                self.assertFalse(self.observe(proc,cg,props).cgroup_valid)

    def test_bounds_and_populated_mismatches(self):
        cases = [('cgroup.procs','1'*65537), ('cgroup.events','populated 0\n'),
                 ('cgroup.events','populated 1\nfrozen 2\n'), ('cgroup.events','populated\n')]
        for name,text in cases:
            td, proc, cg, props = self.fixture(); self.addCleanup(td.cleanup)
            (cg/CONTROL.lstrip('/')/name).write_text(text)
            with self.subTest(name=name,text=text[:25]):
                self.assertFalse(self.observe(proc,cg,props).cgroup_valid)

    def test_surviving_child_is_populated_even_with_no_main(self):
        td, proc, cg, props = self.fixture(pids=(12,)); self.addCleanup(td.cleanup)
        group = cg/CONTROL.lstrip('/'); child=group/'child'; child.mkdir()
        (group/'cgroup.procs').write_text(''); (child/'cgroup.procs').write_text('12\n')
        (child/'cgroup.events').write_text('populated 1\n'); props['MainPID']='0'
        result=self.observe(proc,cg,props)
        self.assertTrue(result.cgroup_valid); self.assertTrue(result.populated)
        self.assertEqual([x.pid for x in result.members],[12]); self.assertFalse(result.owner_release_proof)

    def test_strict_property_types_and_fixed_query(self):
        for field,value in [('MainPID','-1'),('MainPID',True),('NRestarts','1.0'),
                            ('InvocationID','arbitrary'),('ActiveState','SECRET'),('ControlGroup','/')]:
            td,proc,cg,props=self.fixture();self.addCleanup(td.cleanup);props[field]=value
            with self.subTest(field=field,value=value):
                self.assertFalse(self.observe(proc,cg,props).cgroup_valid)
        td,proc,cg,props=self.fixture();self.addCleanup(td.cleanup)
        calls=[]
        result=observe(proc_root=proc,cgroup_root=cg,show=lambda *args:calls.append(args) or props)
        self.assertTrue(result.cgroup_valid)
        self.assertEqual(calls,[(observer.UNIT,observer.PROPERTIES)]*2)

if __name__ == "__main__": unittest.main()
