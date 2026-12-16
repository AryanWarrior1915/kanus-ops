import contextlib, io, json, pathlib, tempfile, types, unittest
from unittest.mock import patch
import vps_install as subject

KEY = "us1.e30.invalid"


class Stream(io.BytesIO):
    code = 200
    headers = {"Content-Type": "text/event-stream"}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class VPSTests(unittest.TestCase):
    def test_public_route_waits_for_verified_marker_after_nginx_reload(self):
        old = (200, {"X-KANUS-Operator-Proxy": "v1"}, b"ok")
        new = (200, {"X-KANUS-Model-Pipeline": "v1"}, b"ok")
        with patch.object(
            subject, "get", side_effect=[old, old, new]
        ) as get, patch.object(subject.time, "sleep"):
            subject.await_public_health()
            self.assertEqual(get.call_count, 3)
            self.assertTrue(
                all(
                    "kanus_pipeline_probe=" in call.args[0]
                    for call in get.call_args_list
                )
            )

    def test_permanently_old_or_bad_health_never_passes(self):
        for response in [
            (200, {}, b"ok"),
            (503, {"X-KANUS-Model-Pipeline": "v1"}, b"ok"),
            (200, {"X-KANUS-Model-Pipeline": "v1"}, b"bad"),
        ]:
            with patch.object(
                subject, "get", return_value=response
            ) as get, patch.object(subject.time, "sleep"), patch.object(
                subject.time, "monotonic", return_value=0
            ), contextlib.redirect_stdout(
                io.StringIO()
            ) as output:
                with self.assertRaisesRegex(
                    subject.Guard, "public_pipeline_health_not_verified"
                ):
                    subject.await_public_health()
                self.assertEqual(get.call_count, 30)
                self.assertIn('"public_route": "NOT_VERIFIED"', output.getvalue())

    @contextlib.contextmanager
    def prepared_fixture(self, active="inactive", pid="0", enabled="disabled"):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            app = root / "app"
            app.mkdir(mode=0o755)
            unit = root / "service"
            unit.write_bytes(b"fixture-unit")
            unit.chmod(0o644)
            binary = app / "kanus-model-pipeline"
            binary.write_bytes(b"fixture-binary")
            binary.chmod(0o755)
            original_stat = pathlib.Path.stat

            def fixture_stat(path, *args, **kwargs):
                value = original_stat(path, *args, **kwargs)
                return types.SimpleNamespace(
                    st_uid=0, st_mode=value.st_mode, st_size=value.st_size
                )

            def metadata(args):
                self.assertEqual(args[:2], ["systemctl", "show"])
                return {
                    "ActiveState": active,
                    "MainPID": pid,
                    "UnitFileState": enabled,
                }[args[4]]

            with patch.object(subject, "APP", app), patch.object(
                subject, "UNIT", unit
            ), patch.object(pathlib.Path, "stat", fixture_stat), patch.object(
                subject, "command", side_effect=metadata
            ):
                yield app, unit, binary

    def test_identical_stopped_disabled_preparation_can_resume_without_writes(self):
        with self.prepared_fixture(), patch.object(subject, "atomic_write") as write:
            self.assertTrue(
                subject.prepared_installation(b"fixture-binary", b"fixture-unit")
            )
            write.assert_not_called()

    def test_active_enabled_or_changed_preparation_is_never_overwritten(self):
        for active, pid, enabled in [
            ("active", "1", "disabled"),
            ("inactive", "0", "enabled"),
        ]:
            with self.prepared_fixture(active, pid, enabled):
                with self.assertRaises(subject.Guard):
                    subject.prepared_installation(b"fixture-binary", b"fixture-unit")
        with self.prepared_fixture():
            with self.assertRaisesRegex(subject.Guard, "artifacts_differ"):
                subject.prepared_installation(b"different", b"fixture-unit")

    def test_failed_panel_project_test_is_not_suppressed(self):
        result = type("Result", (), {"returncode": 1})()
        with patch.object(subject.subprocess, "run", return_value=result) as run:
            with self.assertRaisesRegex(
                subject.Guard, "panel_project_test_not_completed"
            ):
                subject.panel_project_test()
            self.assertEqual(run.call_args.kwargs["timeout"], 1350)

    def test_only_cloud_run_https_origins_are_accepted(self):
        self.assertEqual(
            subject.managed_origin("https://approved.run.app/"),
            "https://approved.run.app",
        )
        for origin in [
            "http://approved.run.app",
            "https://example.org",
            "https://user:pass@approved.run.app",
            "https://approved.run.app/path",
            "https://approved.run.app?key=fixture",
            "https://approved.run.app:443",
        ]:
            with self.assertRaises(subject.Guard):
                subject.managed_origin(origin)

    def test_live_readiness_requires_matching_build_and_all_guards(self):
        ready = {
            "protocol": "kanus-go-managed-v1",
            "role": "commerce",
            "source_sha256": "fixture",
            "ready": True,
            "adapter_available": True,
            "policy_matches": True,
            "watchdog_fresh": True,
            "quiescent": True,
            "discard_opt_in": True,
        }
        self.assertTrue(subject.ready(ready, "fixture"))
        self.assertFalse(subject.ready(ready, "other"))
        for key in [
            "ready",
            "adapter_available",
            "policy_matches",
            "watchdog_fresh",
            "quiescent",
            "discard_opt_in",
        ]:
            changed = dict(ready)
            changed[key] = False
            self.assertFalse(subject.ready(changed, "fixture"))

    def test_unit_contains_only_public_configuration_and_existing_service_dependency(
        self,
    ):
        unit = subject.unit_bytes(
            pathlib.Path("/opt/kanus-model-pipeline/app"),
            "https://approved.run.app",
            "fixture-model",
        ).decode()
        self.assertIn("127.0.0.1:8791", unit)
        self.assertIn("127.0.0.1:8790", unit)
        self.assertIn("User=uslic", unit)
        self.assertNotIn("EnvironmentFile", unit)
        self.assertNotIn("US_LICENSE_SECRET", unit)
        self.assertNotIn(KEY, unit)

    def test_nonroot_preflight_never_changes_services_or_sends_a_model_request(self):
        with patch.object(subject.os, "geteuid", return_value=1000), patch.object(
            subject, "command"
        ) as command, patch.object(subject, "model_smoke") as smoke:
            with self.assertRaisesRegex(subject.Guard, "root_interactive"):
                subject.install("https://approved.run.app")
            command.assert_not_called()
            smoke.assert_not_called()

    def test_smoke_requires_real_finish_done_and_marker_without_outputting_credential(
        self,
    ):
        stream = b'data: {"choices":[{"index":0,"delta":{"content":"KANUS_MODEL_OK"}}]}\n\ndata: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        with patch.object(
            subject.OPENER, "open", return_value=Stream(stream)
        ), contextlib.redirect_stdout(io.StringIO()) as output:
            subject.model_smoke(KEY, "fixture-model")
            self.assertIn('"model_test": "PASS"', output.getvalue())
            self.assertNotIn(KEY, output.getvalue())
            self.assertNotIn("Bearer", output.getvalue())

    def test_partial_error_or_wrong_model_output_cannot_pass(self):
        cases = [
            b"data: [DONE]\n\n",
            b'data: {"error":{"code":"fixture_error"}}\n\n',
            b'data: {"choices":[{"index":0,"delta":{"content":"KANUS_MODEL_OK"}}]}\n\n',
            b'data: {"choices":[{"index":0,"delta":{"content":"different"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
        ]
        for stream in cases:
            with patch.object(
                subject.OPENER, "open", return_value=Stream(stream)
            ), contextlib.redirect_stdout(io.StringIO()) as output:
                with self.assertRaises(subject.Guard):
                    subject.model_smoke(KEY, "fixture-model")
                self.assertNotIn('"model_test": "PASS"', output.getvalue())
                self.assertNotIn(KEY, output.getvalue())


if __name__ == "__main__":
    unittest.main()
