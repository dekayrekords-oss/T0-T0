import json
import os
import sys
import stat
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import house_native
from house_native import NativeHealthCollector, RunnerResult, _run

UNIT = "toto.service"
CID = "a" * 64
SERVICE_OK = b"LoadState=loaded\nActiveState=active\nSubState=running\n"


class NativeCollectorTests(unittest.TestCase):
    def collector(self, runner, clock=(1, 2)):
        return NativeHealthCollector({"service": UNIT}, {"container": CID},
            runner=runner, clock=iter(clock).__next__)

    def test_service_probe_uses_only_fixed_local_argv(self):
        seen = []
        def runner(argv):
            seen.append(argv)
            return RunnerResult(0, SERVICE_OK)
        result = self.collector(runner).probe("service")
        self.assertEqual(result, {"name": "service", "status": "up", "observed_ns": 2,
                                  "reason": "running_no_healthcheck"})
        self.assertEqual(seen, [["/usr/bin/systemctl", "--no-ask-password", "--no-pager", "show",
            "--property=LoadState,ActiveState,SubState", "--", UNIT]])

    def test_container_probe_uses_only_fixed_local_argv(self):
        seen = []
        def runner(argv):
            seen.append(argv)
            return RunnerResult(0, b'{"status":"running","running":true,"health":"healthy"}')
        self.assertEqual(self.collector(runner).probe("container")["status"], "healthy")
        self.assertEqual(seen, [["/usr/bin/docker", "--config", '/var/empty/toto-house-health',
            "--host", "unix:///var/run/docker.sock", "container",
            "inspect", "--format", house_native._DOCKER_TEMPLATE, CID]])

    def test_allowlist_is_copied_and_immutable(self):
        services, containers = {"service": UNIT}, {"container": CID}
        collector = NativeHealthCollector(services, containers, runner=lambda _: RunnerResult(1, b""),
                                          clock=iter((1, 2)).__next__)
        services["service"], containers["container"] = "other.service", "b" * 64
        self.assertEqual(collector.services["service"], UNIT)
        self.assertEqual(collector.containers["container"], CID)
        with self.assertRaises(TypeError):
            collector.services["service"] = "other.service"

    def test_rejects_empty_duplicate_and_invalid_target_names(self):
        cases = [({}, {}), ({"same": UNIT}, {"same": CID}), ({"bad/name": UNIT}, {})]
        for services, containers in cases:
            with self.subTest(services=services, containers=containers):
                with self.assertRaises(ValueError):
                    NativeHealthCollector(services, containers)

    def test_rejects_non_dict_allowlists(self):
        with self.assertRaises(ValueError):
            NativeHealthCollector([], {})
        with self.assertRaises(ValueError):
            NativeHealthCollector({}, [])

    def test_rejects_invalid_service_units(self):
        for unit in ("not-a-service", "bad/name.service", "-bad.service", 3):
            with self.subTest(unit=unit):
                with self.assertRaises(ValueError):
                    NativeHealthCollector({"service": unit}, {})

    def test_rejects_invalid_container_ids(self):
        for cid in ("a" * 63, "g" * 64, "a" * 64 + " ", 3):
            with self.subTest(cid=cid):
                with self.assertRaises(ValueError):
                    NativeHealthCollector({}, {"container": cid})

    def test_rejects_unallowlisted_probe_before_runner(self):
        called = []
        collector = self.collector(lambda _: called.append(True))
        with self.assertRaises(ValueError):
            collector.probe("unknown")
        self.assertEqual(called, [])

    def test_service_active_running_is_up(self):
        result = self.collector(lambda _: RunnerResult(0, SERVICE_OK)).probe("service")
        self.assertEqual((result["status"], result["reason"]), ("up", "running_no_healthcheck"))

    def test_service_failed_is_unhealthy(self):
        value = b"LoadState=loaded\nActiveState=failed\nSubState=failed\n"
        result = self.collector(lambda _: RunnerResult(0, value)).probe("service")
        self.assertEqual((result["status"], result["reason"]), ("unhealthy", "service_failed"))

    def test_service_nonrunning_or_unloaded_is_unknown(self):
        values = [b"LoadState=loaded\nActiveState=active\nSubState=exited\n",
                  b"LoadState=loaded\nActiveState=inactive\nSubState=dead\n",
                  b"LoadState=not-found\nActiveState=failed\nSubState=failed\n"]
        for value in values:
            with self.subTest(value=value):
                result = self.collector(lambda _, value=value: RunnerResult(0, value)).probe("service")
                self.assertEqual(result["status"], "unknown")

    def test_service_malformed_and_duplicate_properties_are_unknown(self):
        values = [b"LoadState=loaded\nActiveState=active\nSubState=running\nOther=x\n",
                  b"LoadState=loaded\nLoadState=loaded\nSubState=running\n",
                  b"LoadState=loaded\nActiveState=active\n",
                  b"LoadState=loaded\nActiveState=active\nSubState=running\xff\n"]
        for value in values:
            with self.subTest(value=value):
                result = self.collector(lambda _, value=value: RunnerResult(0, value)).probe("service")
                self.assertEqual(result["status"], "unknown")

    def test_container_without_healthcheck_is_up(self):
        value = b'{"status":"running","running":true,"health":null}'
        result = self.collector(lambda _: RunnerResult(0, value)).probe("container")
        self.assertEqual((result["status"], result["reason"]), ("up", "running_no_healthcheck"))

    def test_container_healthy_and_unhealthy_states(self):
        for health, expected in (("healthy", "healthy"), ("unhealthy", "unhealthy")):
            with self.subTest(health=health):
                value = ('{"status":"running","running":true,"health":"%s"}' % health).encode()
                result = self.collector(lambda _, value=value: RunnerResult(0, value)).probe("container")
                self.assertEqual(result["status"], expected)

    def test_container_transitional_stopped_paused_and_inconsistent_states_are_unknown(self):
        values = [b'{"status":"running","running":true,"health":"starting"}',
                  b'{"status":"stopped","running":false,"health":null}',
                  b'{"status":"paused","running":false,"health":null}',
                  b'{"status":"running","running":false,"health":"healthy"}',
                  b'{"status":"stopped","running":true,"health":"healthy"}',
                  b'{"status":"running","running":true,"health":""}']
        for value in values:
            with self.subTest(value=value):
                result = self.collector(lambda _, value=value: RunnerResult(0, value)).probe("container")
                self.assertEqual(result["status"], "unknown")

    def test_container_malformed_duplicate_and_type_inconsistent_are_unknown(self):
        values = [b'{"status":"running","running":"true","health":null}',
                  b'{"status":"running","running":true,"health":1}',
                  b'{"status":"running","status":"running","running":true,"health":null}',
                  b'{"status":"running","running":true}', b'[]']
        for value in values:
            with self.subTest(value=value):
                result = self.collector(lambda _, value=value: RunnerResult(0, value)).probe("container")
                self.assertEqual(result["status"], "unknown")

    def test_runner_exception_and_malformed_result_are_unknown(self):
        runners = [lambda _: (_ for _ in ()).throw(OSError("no socket")), lambda _: object()]
        for runner in runners:
            with self.subTest(runner=runner):
                self.assertEqual(self.collector(runner).probe("service")["reason"], "unavailable")

    def test_runner_timeout_is_unknown_not_offline(self):
        result = self.collector(lambda _: RunnerResult(None, b"", True)).probe("service")
        self.assertEqual((result["status"], result["reason"]), ("unknown", "probe_timeout"))

    def test_late_runner_result_is_unknown(self):
        result = self.collector(lambda _: RunnerResult(0, SERVICE_OK), (10, 2_000_000_011)).probe("service")
        self.assertEqual((result["status"], result["reason"], result["observed_ns"]),
                         ("unknown", "unavailable", 2_000_000_011))

    def test_clock_failure_happens_before_io_and_permanently_latches(self):
        calls = []
        def broken_clock():
            raise OSError("clock unavailable")
        collector = NativeHealthCollector({"service": UNIT}, {}, runner=lambda _: calls.append(True),
                                          clock=broken_clock)
        with self.assertRaises(RuntimeError):
            collector.probe("service")
        with self.assertRaises(RuntimeError):
            collector.probe("service")
        self.assertEqual(calls, [])

    def test_clock_rollback_permanently_latches(self):
        calls = []
        collector = NativeHealthCollector({"service": UNIT}, {},
            runner=lambda _: calls.append(True) or RunnerResult(1, b""),
            clock=iter((5, 6, 4)).__next__)
        collector.probe("service")
        with self.assertRaises(RuntimeError):
            collector.probe("service")
        with self.assertRaises(RuntimeError):
            collector.probe("service")
        self.assertEqual(calls, [True])

    def test_observation_uses_local_end_timestamp_for_each_probe(self):
        collector = NativeHealthCollector({"service": UNIT}, {}, runner=lambda _: RunnerResult(1, b""),
                                          clock=iter((10, 12, 15, 18)).__next__)
        self.assertEqual(collector.probe("service")["observed_ns"], 12)
        self.assertEqual(collector.probe("service")["observed_ns"], 18)

    def test_nonzero_oversize_and_wrong_return_type_are_unknown(self):
        cases = [RunnerResult(1, SERVICE_OK), RunnerResult(0, b"x" * 4097), RunnerResult(True, SERVICE_OK)]
        for value in cases:
            with self.subTest(value=value):
                self.assertEqual(self.collector(lambda _, value=value: value).probe("service")["status"], "unknown")


class NativeRunnerTests(unittest.TestCase):
    def test_docker_config_missing_below_protected_parent_never_opens_file(self):
        directory=SimpleNamespace(st_mode=stat.S_IFDIR|0o755,st_uid=0)
        with mock.patch.object(house_native.os,'lstat',side_effect=[directory,directory,FileNotFoundError()]) as checked:
            house_native._safe_docker_config()
            self.assertEqual([call.args[0] for call in checked.call_args_list],['/','/var','/var/empty'])

    def test_docker_config_rejects_symlink_writable_user_owned_or_nonempty(self):
        good=SimpleNamespace(st_mode=stat.S_IFDIR|0o755,st_uid=0)
        bad=[SimpleNamespace(st_mode=stat.S_IFLNK|0o777,st_uid=0),
             SimpleNamespace(st_mode=stat.S_IFDIR|0o777,st_uid=0),
             SimpleNamespace(st_mode=stat.S_IFDIR|0o755,st_uid=123)]
        for info in bad:
            with self.subTest(info=info), mock.patch.object(house_native.os,'lstat',return_value=info):
                with self.assertRaises(ValueError):house_native._safe_docker_config()
        with mock.patch.object(house_native.os,'lstat',return_value=good):
            with self.assertRaises(ValueError):house_native._safe_docker_config()

    def test_docker_unsafe_config_cannot_spawn_cli(self):
        with mock.patch.object(house_native,'_safe_docker_config',side_effect=ValueError()), mock.patch.object(
                house_native.subprocess,'Popen') as spawn:
            with self.assertRaises(ValueError):_run(['/usr/bin/docker','--version'])
            spawn.assert_not_called()

    def test_docker_metadata_admission_cannot_spawn_after_budget(self):
        with mock.patch.object(house_native,'_safe_docker_config'), mock.patch.object(
                house_native.time,'monotonic',side_effect=[0,3]), mock.patch.object(
                house_native.subprocess,'Popen') as spawn:
            result=_run(['/usr/bin/docker','--version'])
            self.assertEqual(result,RunnerResult(None,b'',True))
            spawn.assert_not_called()

    def test_runner_uses_minimal_environment_and_devnull_stdin(self):
        code = "import json,os; print(json.dumps([sorted(os.environ), os.environ.get('DOCKER_HOST'), os.read(0, 1).decode()]))"
        with mock.patch.dict(os.environ, {"DOCKER_HOST": "tcp://not-local", "DOCKER_CONTEXT": "remote"}):
            result = _run([sys.executable, "-c", code])
        self.assertFalse(result.timed_out)
        self.assertEqual(result.returncode, 0)
        child_env, docker_host, stdin = json.loads(result.stdout)
        self.assertEqual(set(child_env) - {"__CF_USER_TEXT_ENCODING"}, {"LANG", "LC_ALL", "PATH"})
        self.assertIsNone(docker_host)
        self.assertEqual(stdin, "")

    def test_runner_accepts_eof_then_prompt_exit(self):
        result = _run([sys.executable, "-c", "import os,time; os.close(1); time.sleep(.05)"])
        self.assertEqual((result.returncode, result.stdout, result.timed_out), (0, b"", False))

    def test_runner_stops_stdout_flood_at_limit(self):
        result = _run([sys.executable, "-c", "import sys; sys.stdout.write('x'*5000); sys.stdout.flush()"])
        self.assertTrue(result.timed_out)
        self.assertLessEqual(len(result.stdout), house_native._MAX)

    def test_runner_has_two_second_deadline_for_trickle_output(self):
        code = "import sys,time\nfor _ in range(20):\n sys.stdout.write('x'); sys.stdout.flush(); time.sleep(.2)"
        started = time.monotonic()
        result = _run([sys.executable, "-c", code])
        elapsed = time.monotonic() - started
        self.assertTrue(result.timed_out)
        self.assertGreaterEqual(elapsed, 1.7)
        self.assertLess(elapsed, 2.6)

    def test_runner_reaps_sleeping_child_at_deadline(self):
        result = _run([sys.executable, "-c",
                       "import os,time; print(os.getpid(), flush=True); time.sleep(30)"])
        pid = int(result.stdout)
        self.assertTrue(result.timed_out)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_runner_kills_descendant_in_owned_process_group(self):
        code = ("import subprocess,sys,time; child=subprocess.Popen([sys.executable, '-c', "
                "'import time; time.sleep(30)']); print(child.pid, flush=True); time.sleep(30)")
        result = _run([sys.executable, "-c", code])
        pid = int(result.stdout)
        self.assertTrue(result.timed_out)
        deadline = time.monotonic() + .5
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            if time.monotonic() >= deadline:
                self.fail("descendant survived the owned process-group cleanup")
            time.sleep(.01)


if __name__ == "__main__":
    unittest.main()
