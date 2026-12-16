"""Real archived controller + SQLite, fake provider. No cloud/model/VM calls."""

import dataclasses, pathlib, sys, types, unittest
from unittest.mock import patch
import apply_daily_runtime_policy as policy_patch
import kanus_go_bridge as bridge
import test_controller_integration as fixture
from test_bridge import TARGET, KEY, Response


class DailyPolicyTests(unittest.TestCase):
    def setUp(self):
        self.base = fixture.ControllerIntegration()
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.source = (
            pathlib.Path(__file__).parent / "reference/inference_lifecycle.py"
        ).read_text()
        self.module = types.ModuleType("kanus_daily_policy_fixture")
        sys.modules[self.module.__name__] = self.module
        self.addCleanup(sys.modules.pop, self.module.__name__, None)
        exec(
            compile(
                policy_patch.patch_source(self.source), "<patched-reference>", "exec"
            ),
            self.module.__dict__,
        )
        b = self.base
        b.controller = self.module.LifecycleController(
            b.store,
            b.provider,
            [b.policy],
            lambda value: True,
            clock=lambda: b.now[0],
            sleeper=lambda n: b.now.__setitem__(0, b.now[0] + n),
        )
        client = fixture.managed.ManagedModelClient(
            b.controller, {"a100": lambda body: Response()}
        )
        b.app = bridge.GoOwnerBridge(
            lambda e, s: [],
            dict(TARGET, daily_runtime_enforced=False),
            client=client,
            verify=lambda key: key == KEY,
        )
        b.store.change(
            "a100",
            lambda state: state.update(
                day=0, day_seconds=3779.1106991767883, billed_at=b.now[0]
            ),
        )

    def test_exhausted_counter_no_longer_blocks_explicitly_authorized_worker(self):
        status, data = self.base.call()
        self.assertEqual(status, "200 OK")
        self.assertIn(b"[DONE]", data)
        self.assertEqual(self.base.provider.starts, 1)
        state = self.base.store.view("a100")
        self.assertGreaterEqual(state["day_seconds"], 3779.1106991767883)
        self.assertEqual(state["leases"], {})
        self.assertFalse(self.base.app.readiness()["daily_runtime_enforced"])

    def test_exhausted_daily_counter_does_not_force_stop_before_idle(self):
        b = self.base
        b.call()
        b.controller.reconcile(external=True)
        self.assertEqual(b.provider.stops, 0)
        b.now[0] += 601
        b.controller.reconcile(external=True)
        self.assertEqual(b.provider.stops, 1)

    def test_watchdog_capacity_and_uptime_still_fail_closed(self):
        b = self.base
        b.now[0] = 2000
        b.store.watchdog_beat(b.now[0])
        for change, reason in [
            (
                {
                    "leases": {
                        str(i): {"deadline": 2500, "expires": 2100} for i in range(10)
                    }
                },
                "queue is full",
            ),
            ({"run_since": 1}, "uptime limit"),
        ]:
            with self.subTest(change=change):

                def seed(state):
                    state.update(leases={}, run_since=0)
                    state.update(change)

                b.store.change("a100", seed)
                with self.assertRaisesRegex(self.module.LifecycleError, reason):
                    b.controller.acquire("fixture", TARGET["model"])
        b.now[0] += 121
        with self.assertRaisesRegex(self.module.LifecycleError, "watchdog"):
            b.controller.acquire("fixture", TARGET["model"])
        self.assertEqual(b.provider.starts, 0)

    def test_max_uptime_still_stops_an_idle_worker_with_daily_gate_disabled(self):
        b = self.base
        b.call()
        b.now[0] += 1801
        b.controller.reconcile(external=True)
        self.assertEqual(b.provider.stops, 1)

    def test_other_worker_keeps_original_daily_gate_and_counter(self):
        b = self.base
        other = dataclasses.replace(b.policy, instance_id="123456")
        b.controller.policies = {"a100": other}
        with self.assertRaisesRegex(
            self.module.LifecycleError, "daily runtime budget exhausted"
        ):
            b.controller.acquire("fixture", other.model)
        self.assertEqual(b.store.view("a100")["day_seconds"], 3779.1106991767883)

    def test_ready_request_window_keeps_full_600_seconds_after_cold_start(self):
        b = self.base
        b.controller.acquire("fixture", TARGET["model"])
        b.now[0] += 30
        b.controller._start_request_window(b.policy, "fixture")
        lease = b.store.view("a100")["leases"]["fixture"]
        self.assertEqual(lease["deadline"], b.now[0] + 600)

    def test_unknown_runtime_code_cannot_be_patched(self):
        with self.assertRaisesRegex(policy_patch.PolicyPatchError, "identity_mismatch"):
            policy_patch.patch_source(
                self.source.replace(
                    "'daily runtime budget exhausted'", "'changed implementation'"
                )
            )
        with self.assertRaises(policy_patch.PolicyPatchError):
            policy_patch.patch_source(policy_patch.patch_source(self.source))

    def test_requested_change_is_not_reported_ready_without_matching_runtime_patch(
        self,
    ):
        b = self.base
        b.app.target["daily_runtime_enforced"] = True
        self.assertFalse(b.app.readiness()["ready"])
        b.app.target["daily_runtime_enforced"] = False
        self.assertTrue(b.app.readiness()["ready"])


if __name__ == "__main__":
    unittest.main()
