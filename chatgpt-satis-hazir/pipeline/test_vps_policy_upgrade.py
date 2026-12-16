import json, pathlib, tempfile, unittest
from unittest.mock import patch
import vps_policy_upgrade as subject


class PolicyUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = pathlib.Path(self.directory.name) / "route.conf"
        self.path.write_bytes(b"old-route")
        self.routes = {self.path: (b"old-route", b"new-route")}

    def test_success_keeps_original_transport_running_and_changes_route_after_new_verification(
        self,
    ):
        order = []

        def verify_new():
            self.assertEqual(self.path.read_bytes(), b"old-route")
            order.append("new_verified")

        def verify_public():
            self.assertEqual(self.path.read_bytes(), b"new-route")
            order.append("public_verified")

        with patch.object(subject, "command", return_value="") as command:
            subject.route_transaction(
                self.routes,
                lambda: order.append("start"),
                verify_new,
                verify_public,
                lambda: order.append("enable"),
            )
        self.assertEqual(order, ["start", "new_verified", "public_verified", "enable"])
        self.assertEqual(
            [c.args[0] for c in command.call_args_list],
            [["nginx", "-t"], ["systemctl", "reload", "nginx"]],
        )

    def test_failed_public_verification_restores_original_route_and_only_stops_new_service(
        self,
    ):
        def fail():
            raise subject.Guard("fixture_failure")

        with patch.object(subject, "command", return_value="") as command:
            with self.assertRaisesRegex(subject.Guard, "not_completed"):
                subject.route_transaction(
                    self.routes, lambda: None, lambda: None, fail, lambda: None
                )
        self.assertEqual(self.path.read_bytes(), b"old-route")
        calls = [c.args[0] for c in command.call_args_list]
        self.assertIn(
            ["systemctl", "disable", "--now", "kanus-model-policy.service"], calls
        )
        self.assertFalse(
            any(
                "us-license-hook.service" in c or "kanus-model-pipeline.service" in c
                for c in calls
            )
        )

    def test_concurrent_route_change_is_preserved_and_reported_unrestored(self):
        def change():
            self.path.write_bytes(b"concurrent-route")
            raise subject.Guard("fixture")

        with patch.object(subject, "command", return_value="") as command:
            with self.assertRaises(subject.Guard):
                subject.route_transaction(
                    self.routes, lambda: None, lambda: None, change, lambda: None
                )
        self.assertEqual(self.path.read_bytes(), b"concurrent-route")
        self.assertFalse(
            any(
                c.args[0][:3] == ["systemctl", "disable", "--now"]
                for c in command.call_args_list
            )
        )

    def test_stale_plan_blocks_before_new_service_start(self):
        self.path.write_bytes(b"changed")
        with patch.object(subject, "command") as command, patch.object(
            subject, "verify_health"
        ) as start:
            with self.assertRaises(subject.Guard):
                subject.route_transaction(
                    self.routes, start, lambda: None, lambda: None, lambda: None
                )
            start.assert_not_called()
            command.assert_not_called()

    def test_unknown_policy_or_active_work_is_not_ready(self):
        value = dict(
            protocol="kanus-go-managed-v1",
            role="commerce",
            source_sha256="fixture",
            daily_runtime_enforced=False,
            **{
                k: True
                for k in (
                    "ready",
                    "adapter_available",
                    "policy_matches",
                    "watchdog_fresh",
                    "quiescent",
                )
            }
        )
        self.assertTrue(subject.policy_ready(value, "fixture"))
        for key, bad in [
            ("source_sha256", "other"),
            ("daily_runtime_enforced", True),
            ("quiescent", False),
            ("watchdog_fresh", False),
        ]:
            changed = dict(value)
            changed[key] = bad
            self.assertFalse(subject.policy_ready(changed, "fixture"))

    def test_owner_credential_can_only_be_sent_to_pinned_service_and_source_tag(self):
        source = "a" * 64
        expected = "https://kanus-go-aaaaaaaaaa---us-commerce-iqhblf63dq-ez.a.run.app"
        self.assertEqual(subject.policy_origin(expected, source), expected)
        for origin in (
            expected.replace("iqhblf63dq", "untrusted"),
            expected.replace("aaaaaaaaaa", "bbbbbbbbbb"),
            "https://other.run.app",
        ):
            with self.assertRaises(subject.Guard):
                subject.policy_origin(origin, source)

    def test_nonroot_preflight_never_reads_private_license_or_changes_services(self):
        with patch.object(subject.os, "geteuid", return_value=1000), patch.object(
            subject, "owner_credential"
        ) as owner, patch.object(subject, "command") as command, patch.object(
            subject, "get"
        ) as network:
            with self.assertRaises(subject.Guard):
                subject.install("https://other.run.app")
            owner.assert_not_called()
            command.assert_not_called()
            network.assert_not_called()

    def test_public_health_requires_exact_new_route_and_pipeline_marker(self):
        headers = {
            "X-KANUS-Model-Pipeline": "v1",
            "X-KANUS-Managed-Origin": "https://expected.run.app",
        }
        with patch.object(subject, "get", return_value=(200, headers, b"ok")):
            subject.verify_health("https://api.kanus.org", "https://expected.run.app")
        headers["X-KANUS-Managed-Origin"] = "https://old.run.app"
        with patch.object(subject, "get", return_value=(200, headers, b"ok")):
            with self.assertRaises(subject.Guard):
                subject.verify_health(
                    "https://api.kanus.org", "https://expected.run.app"
                )

    def test_unit_keeps_private_loopback_and_existing_user_sandbox(self):
        value = subject.new_unit(
            "/opt/kanus-model-policy/kanus-model-pipeline", "https://candidate.run.app"
        )
        for fragment in (
            b"--listen=127.0.0.1:8792",
            b"User=uslic",
            b"NoNewPrivileges=true",
            b"ProtectSystem=strict",
            b"--legacy=http://127.0.0.1:8790",
        ):
            self.assertIn(fragment, value)
        self.assertNotIn(b"8791", value)

    def test_artifact_guard_rejects_symlink_and_modified_files(self):
        subject.safe_existing_file(self.path, b"old-route")
        with self.assertRaises(subject.Guard):
            subject.safe_existing_file(self.path, b"other")
        link = self.path.parent / "alias"
        link.symlink_to(self.path)
        with self.assertRaises(subject.Guard):
            subject.safe_existing_file(link, b"old-route")


if __name__ == "__main__":
    unittest.main()
