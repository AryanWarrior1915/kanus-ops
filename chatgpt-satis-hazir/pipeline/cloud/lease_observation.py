"""Per-request diagnostic wrapper; delegates all policy and lease decisions.

No retries or deadline changes are added. The opt-in verified provider guard
may read/repair a confirmed failed intent before admission; ordinary paths only
delegate existing policy and lease decisions.
Only fixed failure codes and observed numeric timings leave this wrapper.
"""
import copy
import contextlib
from gce_start_guard import GuardedGCEProvider, StartFailure, FAILURE_CODES as START_FAILURE_CODES
import math
import threading
import urllib.error

FAILURES = {
    'worker startup deadline exceeded': 'startup_deadline_elapsed',
    'absolute request deadline exceeded': 'request_deadline_elapsed',
    'request lease expired': 'request_lease_expired',
    'request reservation is no longer active': 'owner_authority_check_failed',
    'external watchdog not verified': 'watchdog_unavailable',
    'daily start budget exhausted': 'daily_starts_exhausted',
    'request cannot fit before worker uptime limit': 'uptime_window_insufficient',
    'worker draining for uptime limit': 'uptime_window_insufficient',
    'cloud instance identity changed': 'provider_instance_identity_mismatch',
    'running worker has not been explicitly migrated to managed service': 'worker_management_unverified',
    'request cancelled': 'request_canceled',
}
FAILURE_CODES = frozenset(FAILURES.values()) | {'provider_http_503', 'provider_http_403', 'provider_http_429', 'provider_transport_timeout', 'preparation_failed', 'lifecycle_failed'} | START_FAILURE_CODES


class ObservedController:
    def __init__(self, delegate):
        self._delegate = delegate
        self._lock = threading.RLock()
        self._observed = {'phase': 'created'}

    def __getattr__(self, name):
        return getattr(self._delegate, name)

    def _time(self, key):
        try:
            now = self._delegate.clock()
            if type(now) in (int, float) and math.isfinite(now) and 0 <= now <= 1e12:
                self._observed[key] = now
        except Exception:
            pass

    def _failure(self, error, stage):
        # Do not retain exception objects/messages or credentials in telemetry.
        code = 'preparation_failed' if stage == 'preparing' else 'lifecycle_failed'
        if isinstance(error,StartFailure):
            code=error.code
        elif type(error).__name__ == 'LifecycleError':
            code = FAILURES.get(str(error), code)
        elif isinstance(error, urllib.error.HTTPError) and error.code in (403, 429, 503):
            code = 'provider_http_' + str(error.code)
        elif isinstance(error, TimeoutError):
            code = 'provider_transport_timeout'
        with self._lock:
            if 'failure_code' not in self._observed:
                self._observed.update(phase='failed', failure_code=code, failure_stage=stage)
                self._time('failed_at_unix')

    def lease_observation(self):
        with self._lock:
            return dict(self._observed)

    def acquire(self, reservation, model, deadline=None):
        try:
            provider=getattr(self._delegate,'provider',None)
            if isinstance(provider,GuardedGCEProvider):
                provider.repair_before_admission(self._delegate.policy_for_model(model),reservation)
            # Preserve the original call form and its deadline validation.
            result = (self._delegate.acquire(reservation, model) if deadline is None
                      else self._delegate.acquire(reservation, model, deadline))
        except Exception as error:
            self._failure(error, 'admission')
            raise
        policy, _ = result
        with self._lock:
            self._observed['phase'] = 'admitted'
            for field, key in (('boot_seconds', 'boot_limit_seconds'), ('request_seconds', 'request_limit_seconds'), ('lease_seconds', 'heartbeat_lease_seconds')):
                value = getattr(policy, field, None)
                if type(value) is int and 1 <= value <= 86400:
                    self._observed[key] = value
            self._time('admitted_at_unix')
        return result

    def ensure_ready(self, policy, reservation, cancel=None):
        with self._lock:
            self._observed['phase'] = 'preparing'
            self._time('preparing_at_unix')
        try:
            provider=getattr(self._delegate,'provider',None)
            scope=provider.request_scope(policy,reservation,cancel) if isinstance(provider,GuardedGCEProvider) else contextlib.nullcontext()
            with scope:
                result = self._delegate.ensure_ready(policy, reservation, cancel)
        except Exception as error:
            self._failure(error, 'preparing')
            raise
        with self._lock:
            # A concurrent failure remains authoritative for this request.
            if 'failure_code' not in self._observed:
                self._observed['phase'] = 'ready'
                self._time('ready_observed_at_unix')
        return result

    def heartbeat(self, policy, reservation):
        try:
            return self._delegate.heartbeat(policy, reservation)
        except Exception as error:
            self._failure(error, 'heartbeat')
            raise


def observed_client(client):
    cloned = copy.copy(client)
    cloned.controller = ObservedController(client.controller)
    return cloned
