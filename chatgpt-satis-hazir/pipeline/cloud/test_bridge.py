import contextlib, copy, io, json, pathlib, sys, tempfile, types, unittest
from unittest.mock import patch
import kanus_go_bridge as bridge

TARGET = {
    "project": "project-27082a40-6083-4952-9db",
    "zone": "europe-west4-b",
    "instance": "ds-a100",
    "instance_id": "6979174631840438511",
    "model": "deepseek-v4.1-flash",
    "source_sha256": "fixture-source",
    "role": "commerce",
}
KEY = "us1.e30.invalid"


class Store:
    def __init__(self):
        self.fresh = True
        self.leases = {}

    def watchdog_fresh(self, now):
        return self.fresh

    def view(self, key):
        return {"leases": self.leases}


class Controller:
    def __init__(self):
        self.authorize = lambda identifier: identifier == "legacy-reservation"
        self.store = Store()
        self.calls = []
        self.clock = lambda: 100
        self.policy = types.SimpleNamespace(
            **{
                key: value
                for key, value in TARGET.items()
                if key not in ("source_sha256", "role")
            },
            key="a100",
            idle_seconds=600,
            max_uptime_seconds=1800,
            daily_runtime_seconds=3600,
            require_watchdog=True,
            adopt_running=False,
            preserve_local_ssd=False
        )

    def policy_for_model(self, model):
        if model != self.policy.model:
            raise RuntimeError("model")
        return self.policy


class Response:
    status = 200
    headers = {"Content-Type": "text/event-stream"}

    def __init__(self):
        self.closed = False
        self.blocks = [
            b": us worker preparing or processing\n\n",
            b'data: {"choices":[{"index":0,"delta":{"content":"fixture"}}]}\n\ndata: {"choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n',
        ]

    def read1(self, n):
        return self.blocks.pop(0) if self.blocks else b""

    def close(self):
        self.closed = True


class ManagedModelClient:
    def __init__(self):
        self.controller = Controller()
        self.responses = []

    def models(self):
        self.controller.calls.append("models")
        response = io.BytesIO(
            json.dumps(
                {"data": [{"id": TARGET["model"], "status": {"value": "unloaded"}}]}
            ).encode()
        )
        response.status = 200
        return response

    def metered(self, body, identifier):
        if not self.controller.authorize(identifier):
            raise RuntimeError("not reserved")
        self.controller.calls.append("metered")
        response = Response()
        self.responses.append(response)
        return response


class BridgeTests(unittest.TestCase):
    def make(self, verify=lambda key: key == KEY, target=None):
        client = ManagedModelClient()
        self.legacy_calls = []

        def old(environ, start):
            self.legacy_calls.append(environ)
            start("201 Created", [("X-Old", "preserved")])
            return [b"unchanged"]

        return (
            bridge.GoOwnerBridge(
                old,
                dict(TARGET) if target is None else target,
                client=client,
                verify=verify,
            ),
            client,
        )

    def invoke(self, app, path, method="GET", key=KEY, payload=None, consume=True):
        raw = json.dumps(payload).encode() if payload is not None else b""
        self.status = None
        self.headers = None

        def start(status, headers):
            self.status = status
            self.headers = dict(headers)

        result = app(
            {
                "PATH_INFO": path,
                "REQUEST_METHOD": method,
                "HTTP_AUTHORIZATION": "Bearer " + key,
                "CONTENT_LENGTH": str(len(raw)),
                "wsgi.input": io.BytesIO(raw),
            },
            start,
        )
        if not consume:
            return result
        try:
            return b"".join(result)
        finally:
            if hasattr(result, "close"):
                result.close()

    def request(self):
        return {
            "model": TARGET["model"],
            "stream": True,
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "synthetic fixture"}],
        }

    def test_legacy_paths_and_authorization_are_preserved(self):
        app, client = self.make()
        self.assertEqual(
            self.invoke(
                app,
                "/webhooks/shopify/orders-paid",
                "POST",
                payload={"synthetic": True},
            ),
            b"unchanged",
        )
        self.assertEqual(self.status, "201 Created")
        self.assertEqual(client.controller.calls, [])
        self.assertTrue(client.controller.authorize("legacy-reservation"))
        self.assertFalse(client.controller.authorize("other"))

    def test_isolated_commerce_tag_cannot_issue_or_send_customer_mail(self):
        app, client = self.make(target=dict(TARGET, isolated_tag_only=True))
        for path in [
            "/account/register",
            "/webhooks/shopify/orders-paid",
            "/license/mint",
            "/ready",
        ]:
            self.invoke(app, path, "POST", payload={"fixture": True})
            self.assertEqual(self.status, "404 Not Found")
        self.assertEqual(self.legacy_calls, [])
        self.assertEqual(client.controller.calls, [])

    def test_existing_cloud_run_health_probes_are_forwarded_without_resource_calls(
        self,
    ):
        app, client = self.make(target=dict(TARGET, isolated_tag_only=True))
        for path in ["/health", "/healthz", "/ready", "/readyz"]:
            self.invoke(app, path, "GET")
            self.assertEqual(self.status, "201 Created")
        self.assertEqual(len(self.legacy_calls), 4)
        self.assertEqual(client.controller.calls, [])
        self.assertEqual(app.registry.entries, {})

    def test_metadata_does_not_reserve_or_start(self):
        app, client = self.make()
        result = json.loads(self.invoke(app, "/kanus-go/v1/models"))
        self.assertEqual(self.status, "200 OK")
        self.assertEqual(client.controller.calls, ["models"])
        self.assertEqual(len(app.registry.entries), 0)
        self.assertEqual(result["data"][0]["status"]["value"], "unloaded")

    def test_owner_stream_closes_and_never_persists_credential(self):
        app, client = self.make()
        data = self.invoke(
            app, "/kanus-go/v1/chat/completions", "POST", payload=self.request()
        )
        self.assertIn(b"[DONE]", data)
        self.assertNotIn(KEY.encode(), data)
        self.assertEqual(app.registry.entries, {})
        self.assertTrue(client.responses[0].closed)

    def test_unknown_owner_never_reaches_managed_client(self):
        app, client = self.make()
        self.invoke(
            app,
            "/kanus-go/v1/chat/completions",
            "POST",
            key="us1.e30.rejected",
            payload=self.request(),
        )
        self.assertEqual(self.status, "401 Unauthorized")
        self.assertEqual(client.controller.calls, [])

    def test_policy_and_watchdog_gates_fail_before_admission(self):
        for attribute, value in [
            ("idle_seconds", 599),
            ("max_uptime_seconds", 1801),
            ("daily_runtime_seconds", 3601),
            ("require_watchdog", False),
            ("adopt_running", True),
            ("preserve_local_ssd", True),
        ]:
            with self.subTest(attribute=attribute):
                app, client = self.make()
                setattr(client.controller.policy, attribute, value)
                self.invoke(
                    app, "/kanus-go/v1/chat/completions", "POST", payload=self.request()
                )
                self.assertEqual(self.status, "503 Service Unavailable")
                self.assertEqual(client.controller.calls, [])
        app, client = self.make()
        client.controller.store.fresh = False
        self.invoke(
            app, "/kanus-go/v1/chat/completions", "POST", payload=self.request()
        )
        self.assertEqual(self.status, "503 Service Unavailable")
        self.assertEqual(client.controller.calls, [])

    def test_request_bounds_do_not_reserve(self):
        for change in [
            {"model": "other"},
            {"stream": False},
            {"max_tokens": 8193},
            {"messages": []},
            {"unexpected": "value"},
        ]:
            with self.subTest(change=change):
                app, client = self.make()
                payload = self.request()
                payload.update(change)
                self.invoke(
                    app, "/kanus-go/v1/chat/completions", "POST", payload=payload
                )
                self.assertEqual(self.status, "400 Bad Request")
                self.assertEqual(client.controller.calls, [])

    def test_uniterated_stream_disconnect_releases(self):
        app, client = self.make()
        stream = self.invoke(
            app,
            "/kanus-go/v1/chat/completions",
            "POST",
            payload=self.request(),
            consume=False,
        )
        stream.close()
        stream.close()
        self.assertTrue(client.responses[0].closed)
        self.assertEqual(app.registry.entries, {})

    def test_header_send_failure_closes_response(self):
        app, client = self.make()
        raw = json.dumps(self.request()).encode()

        def broken(status, headers):
            raise ConnectionError("fixture")

        with self.assertRaises(ConnectionError):
            app(
                {
                    "PATH_INFO": "/kanus-go/v1/chat/completions",
                    "REQUEST_METHOD": "POST",
                    "HTTP_AUTHORIZATION": "Bearer " + KEY,
                    "CONTENT_LENGTH": str(len(raw)),
                    "wsgi.input": io.BytesIO(raw),
                },
                broken,
            )
        self.assertTrue(client.responses[0].closed)
        self.assertEqual(app.registry.entries, {})

    def test_revocation_is_rechecked_without_revealing_key(self):
        now = [0]
        valid = [True]
        registry = bridge.OwnerReservations(
            lambda key: False, lambda key: valid[0], lambda: now[0]
        )
        identifier = registry.register(KEY)
        self.assertTrue(registry.authorize(identifier))
        now[0] = 6
        valid[0] = False
        self.assertFalse(registry.authorize(identifier))
        self.assertNotIn(KEY, identifier)

    def test_readiness_checks_current_policy_and_active_leases(self):
        app, client = self.make()
        result = json.loads(self.invoke(app, "/kanus-go/ready"))
        self.assertTrue(result["ready"])
        self.assertTrue(result["quiescent"])
        client.controller.store.leases = {
            "active-lease-do-not-expose": {"expires": 110, "deadline": 120}
        }
        result = json.loads(self.invoke(app, "/kanus-go/ready"))
        self.assertFalse(result["quiescent"])
        self.assertNotIn("active-lease-do-not-expose", str(result))

    def test_watchdog_role_cannot_invoke_models_or_mutate_authorization(self):
        controller = Controller()
        original = controller.authorize
        target = dict(TARGET, role="watchdog")
        app = bridge.GoOwnerBridge(lambda e, s: [], target, client=controller)
        with patch.dict("os.environ", {"US_ALLOW_DISCARD_LOCAL_SSD": "1"}):
            self.assertTrue(json.loads(self.invoke(app, "/kanus-go/ready"))["ready"])
        self.invoke(
            app, "/kanus-go/v1/chat/completions", "POST", payload=self.request()
        )
        self.assertEqual(self.status, "404 Not Found")
        self.assertIs(controller.authorize, original)
        self.assertEqual(controller.calls, [])

    def test_bounded_existing_client_discovery_and_ambiguity(self):
        client = ManagedModelClient()

        def app(environ, start):
            return client.models()

        self.assertIs(bridge.find_object(app, "ManagedModelClient"), client)
        with self.assertRaises(bridge.BridgeError):
            bridge.find_object(
                {"a": ManagedModelClient(), "b": ManagedModelClient()},
                "ManagedModelClient",
            )

    def test_missing_runtime_surface_blocks_new_namespace_only(self):
        def old(environ, start):
            start("200 OK", [])
            return [b"legacy"]

        app = bridge.GoOwnerBridge(old, dict(TARGET))
        self.assertFalse(json.loads(self.invoke(app, "/kanus-go/ready"))["ready"])
        self.assertEqual(self.invoke(app, "/old"), b"legacy")


class ResourceStatusTests(unittest.TestCase):
    make = BridgeTests.make
    invoke = BridgeTests.invoke

    def setUp(self):
        self.app, self.client = self.make(target=dict(TARGET, diagnostics_only=True))
        self.policy = self.client.controller.policy
        self.policy.request_seconds = 600
        self.policy.capacity = 10
        self.policy.daily_starts = 6
        self.state = dict(
            day=1,
            day_seconds=300,
            billed_at=90000,
            run_since=0,
            starts=2,
            leases={},
            provider_status="TERMINATED",
            op=None,
        )
        self.client.controller.clock = lambda: 90000
        self.client.controller.store.view = lambda key: self.state

    def snapshot(self, **changes):
        return bridge.resource_snapshot(
            self.policy, dict(self.state, **changes), 90000, True
        )

    def test_authenticated_status_cannot_create_reservation_or_call_model(self):
        before = copy.deepcopy(self.state)
        self.state["error"] = "PRIVATE_PROVIDER_DETAIL"
        result = json.loads(self.invoke(self.app, "/kanus-go/v1/resources/status"))
        self.assertEqual(self.status, "200 OK")
        self.assertFalse(result["reservation_created"])
        self.assertEqual(
            result["projection_result"],
            "NO_REFERENCE_BLOCK_FOUND; actual admission not tested",
        )
        self.assertEqual(self.client.controller.calls, [])
        self.assertEqual(self.app.registry.entries, {})
        self.assertEqual(self.state, dict(before, error="PRIVATE_PROVIDER_DETAIL"))
        self.assertNotIn(KEY, str(result))
        self.assertNotIn("PRIVATE_PROVIDER_DETAIL", str(result))
        self.assertEqual(self.headers["Cache-Control"], "no-store")

    def test_diagnostic_tag_rejects_all_model_methods_and_unknown_owners(self):
        for path in ("/kanus-go/v1/models", "/kanus-go/v1/chat/completions"):
            for method in ("GET", "POST"):
                self.invoke(self.app, path, method)
                self.assertEqual(self.status, "404 Not Found")
        self.invoke(self.app, "/kanus-go/v1/resources/status", key="")
        self.assertEqual(self.status, "401 Unauthorized")
        self.invoke(self.app, "/kanus-go/v1/resources/status", "POST")
        self.assertEqual(self.status, "405 Method Not Allowed")
        self.assertEqual(self.client.controller.calls, [])
        self.assertEqual(self.app.registry.entries, {})

    def test_full_request_window_is_required_even_with_some_daily_time_left(self):
        result = self.snapshot(day_seconds=3100)
        self.assertEqual(result["projected_runtime_remaining_seconds"], 500)
        self.assertEqual(
            result["reference_block_reasons"], ["daily_runtime_window_insufficient"]
        )
        self.assertEqual(self.snapshot(day_seconds=3000)["reference_block_reasons"], [])

    def test_uptime_draining_and_stored_stopped_state_are_distinguished(self):
        result = self.snapshot(run_since=88700, billed_at=89990)
        self.assertIn("uptime_window_insufficient", result["reference_block_reasons"])
        self.assertEqual(result["projected_day_runtime_seconds"], 310)
        self.assertEqual(self.snapshot(run_since=0)["projected_run_elapsed_seconds"], 0)

    def test_utc_boundary_projection_never_resets_persisted_counters(self):
        state = dict(
            self.state,
            day=0,
            day_seconds=3600,
            starts=6,
            run_since=86300,
            billed_at=86390,
        )
        before = copy.deepcopy(state)
        result = bridge.resource_snapshot(self.policy, state, 86420, True)
        self.assertEqual(result["projected_day_runtime_seconds"], 20)
        self.assertEqual(result["stored_day_runtime_seconds"], 3600)
        self.assertNotIn("daily_starts_exhausted", result["reference_block_reasons"])
        self.assertEqual(state, before)

    def test_capacity_heartbeat_and_start_count_have_separate_reason_codes(self):
        leases = {str(i): {"expires": 90100, "deadline": 90600} for i in range(10)}
        result = bridge.resource_snapshot(
            self.policy, dict(self.state, leases=leases, starts=6), 90000, False
        )
        self.assertEqual(
            set(result["reference_block_reasons"]),
            {"worker_capacity_full", "watchdog_stale", "daily_starts_exhausted"},
        )
        self.assertEqual(
            self.snapshot(leases={"expired": {"expires": 89999, "deadline": 90600}})[
                "active_resource_leases"
            ],
            0,
        )

    def test_missing_or_malformed_counters_fail_closed_without_fake_zero(self):
        for field in ("day", "day_seconds", "billed_at", "run_since", "starts"):
            for value in (None, True, float("nan"), float("inf"), -1):
                with self.subTest(field=field, value=value), self.assertRaises(
                    bridge.BridgeError
                ):
                    self.snapshot(**{field: value})
        for leases in (
            [],
            {"bad": None},
            {"bad": {"expires": "tomorrow", "deadline": 90600}},
        ):
            with self.assertRaises(bridge.BridgeError):
                self.snapshot(leases=leases)
        self.client.controller.store.view = lambda key: {}
        result = json.loads(self.invoke(self.app, "/kanus-go/v1/resources/status"))
        self.assertEqual(self.status, "503 Service Unavailable")
        self.assertEqual(result, {"error": "resource_status_unavailable"})
        self.assertEqual(self.client.controller.calls, [])


if __name__ == "__main__":
    unittest.main()
