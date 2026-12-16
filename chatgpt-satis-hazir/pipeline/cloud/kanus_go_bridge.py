"""NEW Go-owner bridge over the existing managed controller, not an issuer.
No provider.start/stop is called here. Existing ManagedModelClient owns leases.
"""

import datetime, json, math, os, pathlib, sys, threading, time, types, urllib.request, urllib.error, uuid
from provider_native_output import native_client, verified_transport
from provider_output_recovery import recovery_client
from lease_observation import observed_client, FAILURE_CODES
from gce_start_guard import guarded_provider, GuardedGCEProvider, StartFailure

PREFIX = "/kanus-go"
AUTHORITY = "https://api.kanus.org/v1/credits/status"
MAX_BODY = 1 << 20
HEALTH_PATHS = ("/health", "/healthz", "/ready", "/readyz")


def model_metadata(item, model):
    """Project only observed provider context metadata; never a token budget."""
    status_value = item.get("status", {}).get("value", "unknown")
    if status_value not in ("loaded", "loading", "unloaded"):
        status_value = "unknown"
    result = {"id": model, "status": {"value": status_value}}
    context = item.get("max_model_len")
    if type(context) is int and 0 < context <= 1 << 30:
        result["provider_max_model_len"] = context
    if item.get("owned_by") == "vllm":
        result["provider_owner_signal"] = "vllm"
    return result


class BridgeError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise BridgeError("redirect_refused")


OPENER = urllib.request.build_opener(NoRedirect)


def verify_owner(credential):
    if (
        not isinstance(credential, str)
        or len(credential) > 4096
        or any(c.isspace() for c in credential)
        or not credential.startswith("us1.")
    ):
        return False
    request = urllib.request.Request(
        AUTHORITY,
        headers={"Authorization": "Bearer " + credential, "Accept": "application/json"},
    )
    try:
        with OPENER.open(request, timeout=5) as response:
            if response.status != 200:
                return False
            body = response.read(8193)
        if len(body) > 8192:
            return False
        result = json.loads(body)
        if (
            result.get("valid") is not True
            or result.get("unlimited") is not True
            or result.get("revoked") is True
        ):
            return False
        expiry = result.get("expiresAt")
        if expiry and datetime.datetime.fromisoformat(
            expiry.replace("Z", "+00:00")
        ) <= datetime.datetime.now(datetime.timezone.utc):
            return False
        return True
    except Exception:
        return False


def find_object(app, kind):
    queue = [(app, 0)]
    seen = set()
    found = {}
    while queue and len(seen) < 128:
        item, depth = queue.pop(0)
        if id(item) in seen:
            continue
        seen.add(id(item))
        if type(item).__name__ == kind:
            found[id(item)] = item
            continue
        if depth >= 4 or isinstance(
            item, (str, bytes, int, float, bool, type(None), type)
        ):
            continue
        if isinstance(item, types.FunctionType):
            values = [cell.cell_contents for cell in (item.__closure__ or ())]
        elif isinstance(item, dict):
            values = list(item.values())
        elif isinstance(item, (list, tuple)):
            values = list(item)
        else:
            values = list(getattr(item, "__dict__", {}).values())
        queue.extend((value, depth + 1) for value in values)
    if len(found) != 1:
        raise BridgeError("managed_object_not_uniquely_available")
    return next(iter(found.values()))


def policy_matches(policy, target):
    if target.get("runtime_profile") not in (None,"60-10"):
        return False
    if target.get('request_window_seconds') not in (None, 1200) or type(target.get('request_window_seconds', 1200)) is not int:
        return False
    expected = {
        "project": target["project"],
        "zone": target["zone"],
        "instance": target["instance"],
        "instance_id": str(target["instance_id"]),
        "model": target["model"],
        "idle_seconds": 600,
        "max_uptime_seconds": 3600 if target.get("runtime_profile")=="60-10" else 1800,
        "daily_runtime_seconds": 3600,
        "require_watchdog": True,
        "adopt_running": False,
        "preserve_local_ssd": False,
    }
    if target.get('request_window_seconds') == 1200:
        expected['request_seconds'] = 1200
    return all(
        type(getattr(policy, key, None)) is type(value)
        and getattr(policy, key, None) == value
        for key, value in expected.items()
    )


class OwnerReservations:
    """Bounded in-memory capability registry; credentials never reach the DB."""

    def __init__(self, original, verify=verify_owner, clock=time.monotonic):
        self.original = original
        self.verify = verify
        self.clock = clock
        self.lock = threading.RLock()
        self.entries = {}

    def register(self, credential):
        if not self.verify(credential):
            raise BridgeError("owner_license_rejected")
        with self.lock:
            if len(self.entries) >= 10:
                raise BridgeError("owner_queue_full")
            identifier = "kanus-go-" + uuid.uuid4().hex
            self.entries[identifier] = {
                "credential": credential,
                "checked": self.clock(),
                "valid": True,
            }
            return identifier

    def remove(self, identifier):
        with self.lock:
            self.entries.pop(identifier, None)

    def authorize(self, identifier):
        # Owner identifiers are a separate namespace; normal reservations retain
        # the original authorization semantics without a Go API request.
        if not isinstance(identifier, str) or not identifier.startswith("kanus-go-"):
            return self.original(identifier)
        with self.lock:
            entry = self.entries.get(identifier)
            if not entry:
                return False
            if self.clock() - entry["checked"] >= 5:
                entry["valid"] = bool(self.verify(entry["credential"]))
                entry["checked"] = self.clock()
            return entry["valid"]


def resource_snapshot(policy, state, now, watchdog_fresh, daily_runtime_enforced=True, daily_starts_enforced=True):
    """Read-only projection of the archived admission arithmetic; never admission."""
    if state is None:
        return {"state_available": False, "reservation_created": False}
    required = ("day", "day_seconds", "billed_at", "run_since", "starts")
    if (
        not isinstance(state, dict)
        or any(
            type(state.get(key)) not in (int, float)
            or not math.isfinite(state[key])
            or not 0 <= state[key] <= 1e12
            for key in required
        )
        or not math.isfinite(now)
    ):
        raise BridgeError("resource_state_fields_unavailable")
    request = getattr(policy, "request_seconds", None)
    capacity = getattr(policy, "capacity", None)
    starts_limit = getattr(policy, "daily_starts", None)
    if (
        type(request) is not int
        or not 1 <= request <= 1200
        or type(capacity) is not int
        or not 1 <= capacity <= 10
        or type(starts_limit) is not int
        or not 1 <= starts_limit <= 100
    ):
        raise BridgeError("resource_admission_policy_unavailable")
    day = int(now) // 86400
    same_day = state["day"] == day
    runtime = state["day_seconds"] if same_day else 0
    elapsed = max(0, now - state["billed_at"]) if state["billed_at"] else 0
    if not same_day:
        elapsed = min(elapsed, now - day * 86400)
    if state["run_since"]:
        runtime += elapsed
    run_elapsed = max(0, now - state["run_since"]) if state["run_since"] else 0
    leases = state.get("leases", {})
    if not isinstance(leases, dict):
        raise BridgeError("resource_lease_state_unavailable")
    if len(leases) > 10 or any(
        not isinstance(lease, dict)
        or any(
            type(lease.get(key)) not in (int, float)
            or not math.isfinite(lease[key])
            or not 0 <= lease[key] <= 1e12
            for key in ("expires", "deadline")
        )
        for lease in leases.values()
    ):
        raise BridgeError("resource_lease_state_unavailable")
    active = sum(
        1
        for lease in leases.values()
        if lease["expires"] > now and lease["deadline"] > now
    )
    reasons = []
    if not watchdog_fresh:
        reasons.append("watchdog_stale")
    if active >= capacity:
        reasons.append("worker_capacity_full")
    if daily_runtime_enforced and runtime + request > policy.daily_runtime_seconds:
        reasons.append("daily_runtime_window_insufficient")
    if state["run_since"] and run_elapsed + request + 30 > policy.max_uptime_seconds:
        reasons.append("uptime_window_insufficient")
    stored_provider = state.get("provider_status")
    if (
        daily_starts_enforced and stored_provider == "TERMINATED"
        and (state["starts"] if same_day else 0) >= starts_limit
    ):
        reasons.append("daily_starts_exhausted")
    return {
        "state_available": True,
        "reservation_created": False,
        "scope": "READ_ONLY persisted counters plus reference admission projection; no provider call, counter update or real admission",
        "server_utc": datetime.datetime.fromtimestamp(
            now, datetime.timezone.utc
        ).isoformat(),
        "stored_day": state["day"],
        "stored_day_runtime_seconds": state["day_seconds"],
        "stored_billed_at_unix": state["billed_at"],
        "stored_run_since_unix": state["run_since"],
        "stored_daily_starts": state["starts"],
        "stored_provider_status": (
            stored_provider
            if stored_provider
            in ("TERMINATED", "RUNNING", "STOPPING", "PROVISIONING", "STAGING")
            else "unreported"
        ),
        "stored_operation_kind": (
            state.get("op", {}).get("kind")
            if isinstance(state.get("op"), dict)
            and state["op"].get("kind") in ("start", "stop")
            else None
        ),
        "active_resource_leases": active,
        "watchdog_fresh": bool(watchdog_fresh),
        "limits": {
            "daily_runtime": policy.daily_runtime_seconds,
            "daily_runtime_enforced": daily_runtime_enforced,
            "max_uptime": policy.max_uptime_seconds,
            "idle": policy.idle_seconds,
            "request_window": request,
            "capacity": capacity,
            "daily_starts": starts_limit,
            "daily_starts_enforced": daily_starts_enforced,
            "effective_daily_starts_limit": starts_limit if daily_starts_enforced else None,
        },
        "projected_day_runtime_seconds": runtime,
        "projected_runtime_remaining_seconds": (
            max(0, policy.daily_runtime_seconds - runtime)
            if daily_runtime_enforced
            else None
        ),
        "projected_run_elapsed_seconds": run_elapsed,
        "reference_block_reasons": reasons,
        "projection_result": (
            "REFERENCE_BLOCK_PRESENT"
            if reasons
            else "NO_REFERENCE_BLOCK_FOUND; actual admission not tested"
        ),
    }


class LeaseStream:
    def __init__(self, response, registry, identifier):
        self.response = response
        self.registry = registry
        self.identifier = identifier
        self.closed = False

    def window_snapshot(self):
        """Only observed numeric timings; no DB/auth calls or credential values."""
        lease = getattr(self.response, 'lease', None)
        controller = getattr(self.response, 'controller', None)
        if not isinstance(lease, dict) or controller is None:
            return {}
        result = {}
        for key in ('created', 'ready_at', 'deadline'):
            n = lease.get(key)
            if type(n) in (int, float) and math.isfinite(n) and 0 <= n <= 1e12:
                result[key + '_unix'] = n
        try:
            now = controller.clock()
            if type(now) in (int, float) and math.isfinite(now) and 0 <= now <= 1e12:
                result['observed_at_unix'] = now
        except Exception:
            pass
        if 'ready_at_unix' in result and 'deadline_unix' in result:
            result['request_window_seconds'] = max(0, result['deadline_unix'] - result['ready_at_unix'])
        # lease.expires in this object is a stale snapshot; do not diagnose
        # heartbeat expiry from it. The controller owns the persisted lease.
        return result

    def failure(self, error):
        window = self.window_snapshot()
        reason = 'upstream_or_lease_failure'
        observe = getattr(getattr(self.response, 'controller', None), 'lease_observation', None)
        observation = observe() if callable(observe) else {}
        if isinstance(error, BridgeError) and str(error) == 'owner_authorization_expired':
            reason = 'owner_authority_check_failed'
        elif window.get('observed_at_unix', -1) >= window.get('deadline_unix', 1e13):
            reason = 'request_deadline_elapsed'
        elif type(error).__name__ == 'LifecycleError' and str(error) == 'absolute request deadline exceeded':
            reason = 'request_deadline_elapsed'
        elif observation.get('failure_code') in FAILURE_CODES:
            reason = observation['failure_code']
        result = {'code': 'managed_request_failed', 'reason': reason, 'resource_window': window}
        if observation:
            result['lifecycle'] = observation
        return result

    def __iter__(self):
        window_sent = False
        try:
            while True:
                if not self.registry.authorize(self.identifier):
                    raise BridgeError("owner_authorization_expired")
                block = self.response.read1(8192)
                if not window_sent:
                    window = self.window_snapshot()
                    if 'ready_at_unix' in window:
                        yield b': kanus-resource-window ' + json.dumps(window, separators=(',', ':')).encode() + b'\n\n'
                        window_sent = True
                if not block:
                    break
                yield block
        except Exception as error:
            # EOF without a model finish/DONE cannot be accepted as success by panel.
            yield b'event: error\ndata: ' + json.dumps({'error': self.failure(error)}, separators=(',', ':')).encode() + b'\n\n'
        finally:
            self.close()

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.response.close()
        finally:
            self.registry.remove(self.identifier)


class GoOwnerBridge:
    def __init__(self, app, target, client=None, verify=verify_owner):
        self.app = app
        self.target = target
        self.role = target.get("role", "commerce")
        self.client = client
        self.registry = None
        self.controller = None
        try:
            if self.role == "commerce":
                self.client = client or find_object(app, "ManagedModelClient")
                self.controller = self.client.controller
                self.registry = OwnerReservations(self.controller.authorize, verify)
                self.controller.authorize = self.registry.authorize
                if target.get("provider_start_guard")is True:
                    self.controller.provider=guarded_provider(self.controller)
            elif self.role == "watchdog":
                self.controller = client or find_object(app, "LifecycleController")
            else:
                raise BridgeError("unsupported_role")
        except Exception:
            self.client = None
            self.controller = None
            self.registry = None

    def policy(self):
        if self.controller is None:
            raise BridgeError("managed_adapter_unavailable")
        policy = self.controller.policy_for_model(self.target["model"])
        if not policy_matches(policy, self.target):
            raise BridgeError("managed_policy_mismatch")
        guard=self.target.get('provider_start_guard',False)
        if type(guard)is not bool or (guard and (self.role!='commerce' or not isinstance(self.controller.provider,GuardedGCEProvider))):
            raise BridgeError('provider_start_guard_unverified')
        native=self.target.get('native_output_context',False)
        if type(native)is not bool or (native and self.role!='commerce'):
            raise BridgeError('native_policy_configuration')
        recovery=self.target.get('output_recovery',False)
        if type(recovery)is not bool or (recovery and (native or self.role!='commerce')):
            raise BridgeError('output_recovery_configuration')
        self.daily_runtime_enforced(policy)
        self.daily_starts_enforced(policy)
        if self.target.get("runtime_profile")=="60-10":
            module=sys.modules.get(type(self.controller).__module__)
            identity=tuple(self.target[k] for k in ("project","zone","instance","instance_id","model"))
            if getattr(module,"KANUS_RUNTIME_PROFILE_FOR",None)!=identity:
                raise BridgeError("runtime_profile_not_verified")
        if self.target.get('request_window_seconds') == 1200:
            module = sys.modules.get(type(self.controller).__module__)
            identity = tuple(self.target[k] for k in ('project','zone','instance','instance_id','model'))
            if (self.role != 'commerce' or self.target.get('runtime_profile') != '60-10'
                    or self.target.get('output_recovery') is not True
                    or getattr(module, 'KANUS_REQUEST_WINDOW_FOR', None) != identity
                    or getattr(module, 'KANUS_REQUEST_WINDOW_SECONDS', None) != 1200):
                raise BridgeError('request_window_not_verified')
        return policy

    def daily_runtime_enforced(self, policy):
        requested = self.target.get("daily_runtime_enforced", True)
        if type(requested) is not bool:
            raise BridgeError("daily_runtime_policy_invalid")
        module = sys.modules.get(type(self.controller).__module__)
        disabled_for = getattr(module, "KANUS_DAILY_RUNTIME_DISABLED_FOR", None)
        identity = tuple(
            getattr(policy, key, None)
            for key in ("project", "zone", "instance", "instance_id", "model")
        )
        if (not requested and disabled_for != identity) or (
            requested and disabled_for == identity
        ):
            raise BridgeError("daily_runtime_policy_not_verified")
        return requested

    def daily_starts_enforced(self, policy):
        requested=self.target.get('daily_starts_enforced',True)
        module=sys.modules.get(type(self.controller).__module__)
        identity=tuple(getattr(policy,k,None) for k in ('project','zone','instance','instance_id','model'))
        disabled=getattr(module,'KANUS_DAILY_STARTS_DISABLED_FOR',None)==identity
        if type(requested) is not bool or requested==disabled:
            raise BridgeError('daily_starts_policy_not_verified')
        return requested

    def readiness(self):
        result = {
            "protocol": "kanus-go-managed-v1",
            "role": self.role,
            "adapter_available": self.controller is not None,
            "policy_matches": False,
            "watchdog_fresh": False,
            "quiescent": False,
            "source_sha256": self.target.get("source_sha256", ""),
            "daily_runtime_enforced": True,
        }
        try:
            policy = self.policy()
            controller = self.controller
            now = controller.clock()
            result["policy_matches"] = True
            if self.target.get("provider_start_guard")is True:result["provider_start_guard_verified"]=True
            result["daily_runtime_enforced"] = self.daily_runtime_enforced(policy)
            result['daily_starts_enforced'] = self.daily_starts_enforced(policy)
            result["max_uptime"] = policy.max_uptime_seconds
            result["idle"] = policy.idle_seconds
            result['request_window_seconds'] = getattr(policy, 'request_seconds', 600)
            result['request_window_verified'] = self.target.get('request_window_seconds') == 1200
            result["runtime_profile_verified"] = self.target.get("runtime_profile")=="60-10"
            result["watchdog_fresh"] = bool(controller.store.watchdog_fresh(now))
            state = controller.store.view(policy.key) or {}
            result["quiescent"] = not any(
                lease.get("expires", 0) > now and lease.get("deadline", 0) > now
                for lease in state.get("leases", {}).values()
            )
            if self.target.get('native_output_context')is True or self.target.get('output_recovery')is True:
                prefix='native' if self.target.get('native_output_context')is True else 'output_recovery'
                result['native_output_policy_enabled' if prefix=='native' else 'output_recovery_enabled']=True
                try:
                    verified_transport(self.client,policy)
                    result[prefix+'_adapter_verified']=True
                except Exception:result[prefix+'_adapter_verified']=False
        except Exception:
            pass
        result["discard_opt_in"] = (
            self.role != "watchdog"
            or os.environ.get("US_ALLOW_DISCARD_LOCAL_SSD") == "1"
        )
        result["ready"] = all(
            result[key]
            for key in [
                "adapter_available",
                "policy_matches",
                "watchdog_fresh",
                "discard_opt_in",
            ]
        )
        if self.target.get('native_output_context')is True:
            result['ready']=result['ready'] and result.get('native_adapter_verified')is True
        if self.target.get('output_recovery')is True:
            result['ready']=result['ready'] and result.get('output_recovery_adapter_verified')is True
        return result

    @staticmethod
    def reply(start, status, value):
        body = json.dumps(value, separators=(",", ":")).encode()
        start(
            str(status)
            + " "
            + {
                200: "OK",
                400: "Bad Request",
                401: "Unauthorized",
                403: "Forbidden",
                404: "Not Found",
                405: "Method Not Allowed",
                413: "Payload Too Large",
                503: "Service Unavailable",
            }[status],
            [
                ("Content-Type", "application/json"),
                ("Cache-Control", "no-store"),
                ("X-KANUS-Managed", "v1"),
            ],
        )
        return [body]

    def __call__(self, environ, start):
        path = environ.get("PATH_INFO", "")
        method = environ.get("REQUEST_METHOD", "GET")
        if path != PREFIX and not path.startswith(PREFIX + "/"):
            if (
                self.role == "commerce"
                and self.target.get("isolated_tag_only")
                and not (path in HEALTH_PATHS and method == "GET")
            ):
                return self.reply(start, 404, {"error": "route"})
            return self.app(environ, start)
        if path == PREFIX + "/ready":
            if method != "GET":
                return self.reply(start, 405, {"error": "method"})
            ready = self.readiness()
            return self.reply(start, 200 if ready["ready"] else 503, ready)
        if (
            self.target.get("diagnostics_only")
            and path != PREFIX + "/v1/resources/status"
        ):
            return self.reply(start, 404, {"error": "diagnostic_route_only"})
        if self.role != "commerce":
            return self.reply(start, 404, {"error": "route"})
        if path not in [
            PREFIX + "/v1/models",
            PREFIX + "/v1/chat/completions",
            PREFIX + "/v1/resources/status",
            PREFIX + "/v1/resources/start-status",
        ]:
            return self.reply(start, 404, {"error": "route"})
        if method != (
            "GET" if path.endswith(("/models", "/resources/status", "/resources/start-status")) else "POST"
        ):
            return self.reply(start, 405, {"error": "method"})
        header = environ.get("HTTP_AUTHORIZATION", "")
        credential = header[7:] if header.startswith("Bearer ") else ""
        if self.registry is None:
            return self.reply(start, 503, {"error": "managed_adapter_unavailable"})
        if not self.registry.verify(credential):
            return self.reply(start, 401, {"error": "owner_license_rejected"})
        try:
            policy = self.policy()
        except Exception:
            return self.reply(start, 503, {"error": "managed_policy_mismatch"})
        if path.endswith('/resources/start-status'):
            if self.target.get('provider_start_guard')is not True:return self.reply(start,404,{'error':'route'})
            try:return self.reply(start,200,self.controller.provider.operation_status(policy))
            except StartFailure as error:return self.reply(start,503,{'error':'provider_start_status_unavailable','reason':error.code})
            except Exception:return self.reply(start,503,{'error':'provider_start_status_unavailable'})
        if path.endswith("/resources/status"):
            try:
                now = self.controller.clock()
                return self.reply(
                    start,
                    200,
                    resource_snapshot(
                        policy,
                        self.controller.store.view(policy.key),
                        now,
                        self.controller.store.watchdog_fresh(now),
                        self.daily_runtime_enforced(policy),
                        self.daily_starts_enforced(policy),
                    ),
                )
            except Exception:
                return self.reply(start, 503, {"error": "resource_status_unavailable"})
        if method == "GET":
            try:
                response = self.client.models()
                try:
                    if getattr(response, "status", None) != 200:
                        raise BridgeError("model_metadata_rejected")
                    raw = response.read(1_000_001)
                    if len(raw) > 1_000_000:
                        raise BridgeError("model_metadata_too_large")
                    listing = json.loads(raw)
                finally:
                    response.close()
                models = []
                for item in listing.get("data", []):
                    if not isinstance(item, dict) or item.get("id") != policy.model:
                        continue
                    models.append(model_metadata(item, policy.model))
                return self.reply(start, 200, {"data": models})
            except Exception:
                return self.reply(start, 503, {"error": "model_metadata_unavailable"})
        try:
            size = int(environ.get("CONTENT_LENGTH", "0"))
            if not 0 < size <= MAX_BODY:
                return self.reply(start, 413, {"error": "body_bounds"})
            body = environ["wsgi.input"].read(size)
            if len(body) != size:
                raise BridgeError("short_body")
            data = json.loads(body)
            model_default = environ.get("HTTP_X_KANUS_OUTPUT_POLICY") == "model-default"
            if model_default and isinstance(data, dict):
                data.pop("max_tokens", None)
            allowed = {
                "model",
                "messages",
                "max_tokens",
                "stream",
                "temperature",
                "top_p",
                "stop",
            }
            if (
                not isinstance(data, dict)
                or set(data) - allowed
                or data.get("model") != policy.model
                or (not model_default and (
                    type(data.get("max_tokens")) is not int
                    or not 1 <= data["max_tokens"] <= 8192
                ))
                or data.get("stream") is not True
            ):
                raise BridgeError("request_bounds")
            messages = data.get("messages")
            if not isinstance(messages, list) or not 1 <= len(messages) <= 256:
                raise BridgeError("messages")
            for message in messages:
                if (
                    not isinstance(message, dict)
                    or message.get("role")
                    not in ("system", "user", "assistant", "tool")
                    or not isinstance(message.get("content"), str)
                    or not message["content"]
                ):
                    raise BridgeError("messages")
            body = json.dumps(data, separators=(",", ":")).encode()
        except Exception:
            return self.reply(start, 400, {"error": "model_request_bounds"})
        # Registration verifies the license again immediately before acquiring any
        # resource lease. Client creation/acquire enforce watchdog and runtime caps.
        identifier = None
        response = None
        try:
            if not self.readiness()["ready"]:
                return self.reply(start, 503, {"error": "managed_not_ready"})
            identifier = self.registry.register(credential)
            client=self.client
            if model_default and self.target.get('native_output_context')is True:
                client=native_client(self.client,policy)
            elif model_default and self.target.get('output_recovery')is True:
                client=recovery_client(self.client,policy)
            response = observed_client(client).metered(body, identifier)
            if (
                getattr(response, "status", None) != 200
                or "text/event-stream"
                not in response.headers.get("Content-Type", "").lower()
                or not callable(getattr(response, "read1", None))
            ):
                raise BridgeError("managed_rejected")
            stream = LeaseStream(response, self.registry, identifier)
            headers = [
                ("Content-Type", "text/event-stream"),
                ("Cache-Control", "no-store"),
                ("X-Accel-Buffering", "no"),
                ("X-KANUS-Managed", "v1"),
            ]
            if model_default:
                headers.append(("X-KANUS-Output-Policy", "model-default"))
            start(
                "200 OK",
                headers,
            )
            return stream
        except Exception as error:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
            if identifier:
                self.registry.remove(identifier)
            value={"error":"managed_request_not_admitted"}
            if isinstance(error,StartFailure):value["reason"]=error.code
            return self.reply(start,503,value)


def wrap(app):
    try:
        target = json.loads(pathlib.Path("/app/kanus_go_target.json").read_text())
    except Exception:
        target = {}
    return GoOwnerBridge(app, target)
