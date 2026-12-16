"""Actual archived lifecycle/lease code with SQLite and a fake GCE provider.
No production credentials, model, cloud API, VM or service is contacted.
"""

import copy, importlib.util, io, json, pathlib, sys, tempfile, unittest
from unittest.mock import patch
import kanus_go_bridge as bridge
from test_bridge import TARGET, KEY, Response

SOURCE = pathlib.Path(__file__).parent / "reference"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


storage = load("storage", SOURCE / "storage.py")
lifecycle = load("inference_lifecycle", SOURCE / "inference_lifecycle.py")
managed = load("managed_inference", SOURCE / "managed_inference.py")


class FakeGCE:
    def __init__(self, clock):
        self.clock = clock
        self.status = "TERMINATED"
        self.starts = 0
        self.stops = 0

    def describe(self, policy):
        return {
            "id": policy.instance_id,
            "status": self.status,
            "started_at": 1000 if self.status == "RUNNING" else None,
        }

    def start(self, policy, operation):
        self.starts += 1
        self.status = "RUNNING"

    def stop(self, policy, operation):
        self.stops += 1
        self.status = "TERMINATED"

    def model_ready(self, policy):
        return self.status == "RUNNING"


class ControllerIntegration(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.db = pathlib.Path(self.temporary.name) / "fixture.db"
        self.now = [1000.0]
        self.store = lifecycle.LifecycleStore(str(self.db))
        self.store.watchdog_beat(self.now[0])
        self.provider = FakeGCE(lambda: self.now[0])
        self.policy = lifecycle.WorkerPolicy(
            key="a100",
            model=TARGET["model"],
            project=TARGET["project"],
            zone=TARGET["zone"],
            instance=TARGET["instance"],
            instance_id=TARGET["instance_id"],
            upstream="http://127.0.0.1:1",
            idle_seconds=600,
            max_uptime_seconds=1800,
            daily_runtime_seconds=3600,
            preserve_local_ssd=False,
        )

        def sleep(seconds):
            self.now[0] += seconds

        self.controller = lifecycle.LifecycleController(
            self.store,
            self.provider,
            [self.policy],
            lambda identifier: False,
            clock=lambda: self.now[0],
            sleeper=sleep,
        )
        client = managed.ManagedModelClient(
            self.controller, {"a100": lambda body: Response()}
        )
        self.app = bridge.GoOwnerBridge(
            lambda e, s: [], dict(TARGET), client=client, verify=lambda key: key == KEY
        )

    def call(self):
        body = json.dumps(
            {
                "model": TARGET["model"],
                "stream": True,
                "max_tokens": 16,
                "messages": [{"role": "user", "content": "fixture"}],
            }
        ).encode()
        status = []
        stream = self.app(
            {
                "PATH_INFO": "/kanus-go/v1/chat/completions",
                "REQUEST_METHOD": "POST",
                "HTTP_AUTHORIZATION": "Bearer " + KEY,
                "CONTENT_LENGTH": str(len(body)),
                "wsgi.input": io.BytesIO(body),
            },
            lambda s, h: status.append(s),
        )
        try:
            return status[0], b"".join(stream)
        finally:
            if hasattr(stream, "close"):
                stream.close()

    def test_actual_controller_owns_start_lease_release_and_watchdog_stop(self):
        status, data = self.call()
        self.assertEqual(status, "200 OK")
        self.assertIn(b"[DONE]", data)
        self.assertEqual(self.provider.starts, 1)
        state = self.store.view("a100")
        self.assertTrue(state["managed"])
        self.assertEqual(state["leases"], {})
        with self.store.db() as db:
            self.assertNotIn(
                KEY, str(db.execute("SELECT * FROM inference_events").fetchall())
            )
        self.now[0] += 601
        self.controller.reconcile(external=True)
        self.assertEqual(self.provider.stops, 1)

    def test_actual_client_metadata_response_is_read_and_closed_without_start(self):
        status = []
        response = self.app(
            {
                "PATH_INFO": "/kanus-go/v1/models",
                "REQUEST_METHOD": "GET",
                "HTTP_AUTHORIZATION": "Bearer " + KEY,
            },
            lambda s, h: status.append(s),
        )
        data = json.loads(b"".join(response))
        self.assertEqual(status, ["200 OK"])
        self.assertEqual(data["data"][0]["status"]["value"], "unloaded")
        self.assertEqual(self.provider.starts, 0)
        self.assertIsNone(self.store.view("a100"))

    def test_daily_budget_exhaustion_never_starts_fake_provider(self):
        def exhaust(state):
            state["day"] = 0
            state["day_seconds"] = 3600
            state["billed_at"] = self.now[0]

        self.store.change("a100", exhaust)
        status, data = self.call()
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(self.provider.starts, 0)
        self.assertNotIn(b"[DONE]", data)

    def test_read_only_diagnosis_preserves_real_sqlite_rows_and_never_calls_provider(
        self,
    ):
        def seed(state):
            state.update(
                day=0,
                day_seconds=3100,
                billed_at=self.now[0],
                provider_status="TERMINATED",
            )

        self.store.change("a100", seed)
        before = self.store.view("a100")
        with self.store.db() as db:
            events = db.execute("SELECT * FROM inference_events").fetchall()
        status = []
        with patch.object(
            self.provider,
            "describe",
            side_effect=AssertionError("provider read forbidden"),
        ), patch.object(
            self.controller, "acquire", side_effect=AssertionError("acquire forbidden")
        ), patch.object(
            self.store, "change", side_effect=AssertionError("state write forbidden")
        ), patch.object(
            self.store, "event", side_effect=AssertionError("event write forbidden")
        ):
            reply = self.app(
                {
                    "PATH_INFO": "/kanus-go/v1/resources/status",
                    "REQUEST_METHOD": "GET",
                    "HTTP_AUTHORIZATION": "Bearer " + KEY,
                },
                lambda s, h: status.append(s),
            )
            data = json.loads(b"".join(reply))
        self.assertEqual(status, ["200 OK"])
        self.assertEqual(
            data["reference_block_reasons"], ["daily_runtime_window_insufficient"]
        )
        self.assertEqual(self.store.view("a100"), before)
        self.assertEqual(self.provider.starts, 0)
        self.assertEqual(self.provider.stops, 0)
        with self.store.db() as db:
            self.assertEqual(
                db.execute("SELECT * FROM inference_events").fetchall(), events
            )

    def test_projection_matches_archived_accounting_without_mutating_source(self):
        for now, original in [
            (90000, dict(day=1, day_seconds=3000, billed_at=89990, run_since=89000)),
            (86420, dict(day=0, day_seconds=3600, billed_at=86390, run_since=86300)),
        ]:
            original.update(starts=0, leases={})
            before = copy.deepcopy(original)
            accounted = copy.deepcopy(original)
            self.controller._account(accounted, now)
            data = bridge.resource_snapshot(self.policy, original, now, True)
            self.assertEqual(
                data["projected_day_runtime_seconds"], accounted["day_seconds"]
            )
            self.assertEqual(original, before)

    def test_stale_watchdog_never_admits_or_starts(self):
        self.now[0] += 121
        status, data = self.call()
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(self.provider.starts, 0)

    def test_unmanaged_running_vm_is_not_adopted(self):
        self.provider.status = "RUNNING"
        status, data = self.call()
        self.assertNotIn(b"[DONE]", data)
        self.assertEqual(self.provider.starts, 0)
        self.assertEqual(self.provider.stops, 0)


if __name__ == "__main__":
    unittest.main()
