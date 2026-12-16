"""NEW authorized 60/10 and output-policy rollout using a third loopback transport.
Original license/test/operator/pipeline services stay running for continuity/rollback.
"""

import argparse, datetime, hashlib, json, os, pathlib, socket, stat, sys, time
from vps_install import (
    Guard,
    get,
    command,
    managed_origin,
    owner_credential,
    models_check,
    model_smoke,
    unit_bytes,
)
from vps_nginx import atomic_write, plan_routes, rollback_routes

ROOT = pathlib.Path(__file__).resolve().parent
APP = pathlib.Path("/opt/kanus-model-config")
UNIT = pathlib.Path("/etc/systemd/system/kanus-model-config.service")
SERVICE = "kanus-model-config.service"
OLD_ORIGIN = "https://kanus-go-330f6ae7ef---us-commerce-iqhblf63dq-ez.a.run.app"
OLD_BINARY = pathlib.Path("/opt/kanus-model-policy/kanus-model-pipeline")
OLD_SHA = "e86e2d9298ce42d9be074c959a2daaf2097f33273cba5c5f7d1875b1ae0fc5e0"
MODEL = "deepseek-v4.1-flash"
OLD_PORT = 8792
PORT = 8793
OLD_SERVICE = "kanus-model-policy.service"


def safe_existing_file(path, expected):
    metadata = path.lstat()
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != os.geteuid()
        or metadata.st_mode & 0o022
        or path.read_bytes() != expected
    ):
        raise Guard("existing_artifact_identity_not_verified")


def new_unit(binary, origin):
    return unit_bytes(binary, origin, MODEL).replace(
        b"127.0.0.1:8791", ("127.0.0.1:"+str(PORT)).encode()
    )


def policy_ready(value, source):
    return (
        isinstance(value, dict)
        and value.get("protocol") == "kanus-go-managed-v1"
        and value.get("role") == "commerce"
        and value.get("source_sha256") == source
        and value.get("daily_runtime_enforced") is False
        and value.get("max_uptime")==3600
        and value.get("idle")==600
        and value.get("runtime_profile_verified") is True
        and all(
            value.get(k) is True
            for k in (
                "ready",
                "adapter_available",
                "policy_matches",
                "watchdog_fresh",
                "quiescent",
            )
        )
    )


def policy_origin(value, source):
    origin = managed_origin(value)
    if (
        origin
        != "https://kanus-go-" + source[:10] + "---us-commerce-iqhblf63dq-ez.a.run.app"
    ):
        raise Guard("cloud_origin_source_or_service_mismatch")
    return origin


def verify_health(base, origin, timeout=2):
    status, headers, body = get(
        base + "/healthz?kanus_policy_probe=" + str(time.monotonic_ns()),
        timeout=timeout,
    )
    if (
        status != 200
        or body.strip() != b"ok"
        or headers.get("X-KANUS-Model-Pipeline") != "v1"
        or headers.get("X-KANUS-Managed-Origin") != origin
    ):
        raise Guard("new_policy_transport_not_verified")


def route_transaction(routes, start_new, verify_new, verify_public, enable_new):
    saved = {}
    changed = []
    started = False
    for path, (old, new) in routes.items():
        metadata = path.lstat()
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o022
            or path.read_bytes() != old
        ):
            raise Guard("concurrent_or_unsafe_route_change")
        saved[path] = (old, new, metadata)
    try:
        started = True
        start_new()
        verify_new()
        for path, (old, new, metadata) in saved.items():
            if path.read_bytes() != old:
                raise Guard("concurrent_route_change")
            changed.append(path)
            atomic_write(
                path,
                new,
                stat.S_IMODE(metadata.st_mode),
                metadata.st_uid,
                metadata.st_gid,
            )
        command(["nginx", "-t"])
        command(["systemctl", "reload", "nginx"])
        verify_public()
        enable_new()
    except BaseException:
        restored = rollback_routes(saved, changed)
        if changed and restored:
            try:
                command(["nginx", "-t"])
                command(["systemctl", "reload", "nginx"])
            except Exception:
                restored = False
        if started and restored:
            try:
                command(["systemctl", "disable", "--now", SERVICE])
            except Exception:
                restored = False
        print(
            json.dumps(
                {
                    "policy_connection": "FAILED",
                    "original_route_restored": restored,
                    "original_services_stop_sent": False,
                }
            ),
            flush=True,
        )
        raise Guard("policy_connection_not_completed") from None


def install(origin):
    if os.geteuid() != 0 or not sys.stdout.isatty() or os.uname().machine != "x86_64":
        raise Guard("existing_vps_root_linux_amd64_terminal_required")
    manifest = json.loads((ROOT / "config-vps-manifest.json").read_text())
    source = manifest["cloud_source_sha256"]
    origin = policy_origin(origin, source)
    binary = (ROOT / manifest["binary"]).read_bytes()
    if hashlib.sha256(binary).hexdigest() != manifest[
        "binary_sha256"
    ] or not binary.startswith(b"\x7fELF"):
        raise Guard("new_transport_binary_identity_mismatch")
    old_binary = OLD_BINARY.read_bytes()
    if hashlib.sha256(old_binary).hexdigest() != OLD_SHA:
        raise Guard("old_transport_binary_changed")
    safe_existing_file(OLD_BINARY, old_binary)
    safe_existing_file(
        pathlib.Path("/etc/systemd/system")/OLD_SERVICE,
        unit_bytes(OLD_BINARY, OLD_ORIGIN, MODEL).replace(b"127.0.0.1:8791",("127.0.0.1:"+str(OLD_PORT)).encode()),
    )
    for service in (
        "us-license-hook.service",
        "kanus-operator-proxy.service",
        OLD_SERVICE,
    ):
        if command(["systemctl", "is-active", service]) != "active":
            raise Guard("required_original_service_not_active")
    status, _, body = get(origin + "/kanus-go/ready")
    if status != 200 or not policy_ready(json.loads(body), source):
        raise Guard("cloud_daily_policy_not_verified")
    if APP.exists() or UNIT.exists():
        raise Guard("policy_transport_already_exists_do_not_overwrite")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", PORT))
    routes = plan_routes(pathlib.Path("/etc/nginx"), OLD_PORT, PORT)
    command(["nginx", "-t"])
    credential = owner_credential()
    try:
        status, _, body = get(origin + "/kanus-go/v1/resources/status", credential)
        counters = json.loads(body)
        if (
            status != 200
            or counters.get("limits", {}).get("daily_runtime_enforced") is not False
            or counters.get("limits", {}).get("max_uptime") != 3600
            or counters.get("limits", {}).get("idle") != 600
        ):
            raise Guard("cloud_counter_policy_not_verified")
        backup = pathlib.Path(
            "/var/backups/"+APP.name
        ) / datetime.datetime.now(
            datetime.timezone(datetime.timedelta(hours=3))
        ).strftime(
            "%Y%m%dT%H%M%S%z"
        )
        backup.mkdir(parents=True, mode=0o700)
        backup.parent.chmod(0o700)
        for index, (path, (old, new)) in enumerate(routes.items()):
            snapshot = backup / ("route-" + str(index) + ".conf")
            snapshot.write_bytes(old)
            snapshot.chmod(0o600)
        APP.mkdir(mode=0o755)
        destination = APP / "kanus-model-pipeline"
        atomic_write(destination, binary, 0o755)
        atomic_write(UNIT, new_unit(destination, origin), 0o644)
        command(["systemctl", "daemon-reload"])

        def verify_new():
            for _ in range(40):
                try:
                    verify_health("http://127.0.0.1:"+str(PORT), origin)
                    break
                except Exception:
                    time.sleep(0.2)
            else:
                raise Guard("new_loopback_not_healthy")

        def verify_public():
            for _ in range(30):
                try:
                    verify_health("https://api.kanus.org", origin, timeout=3)
                    break
                except Exception:
                    time.sleep(1)
            else:
                raise Guard("public_policy_route_not_verified")
            status, _, _ = get("https://api.kanus.org/v1/models")
            if status != 401:
                raise Guard("unauthorized_model_access_changed")

        route_transaction(
            routes,
            lambda: command(["systemctl", "start", SERVICE]),
            verify_new,
            verify_public,
            lambda: command(["systemctl", "enable", SERVICE]),
        )
        print(
            json.dumps(
                {
                    "daily_runtime_enforced": False,
                    "max_uptime": 3600,
                    "idle": 600,
                    "counter_reset": False,
                    "public_policy_route": "VERIFIED",
                    "native_windows": "NOT TESTED",
                    "project_creation": "NOT TESTED",
                }
            ),
            flush=True,
        )
        print(json.dumps({"configuration_connection":"VERIFIED","model_request_sent":False,"output_policy":"model-default","model_e2e":"NOT TESTED"}),flush=True)
    finally:
        credential = ""


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--managed-origin", required=True)
    args = parser.parse_args()
    try:
        install(args.managed_origin)
    except Guard as error:
        print("POLICY_VPS_BLOCKED: " + str(error))
        sys.exit(1)
    except Exception:
        print("POLICY_VPS_BLOCKED: private details suppressed")
        sys.exit(1)
