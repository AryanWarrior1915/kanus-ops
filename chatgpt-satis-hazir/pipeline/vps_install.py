"""Zero-downtime model ingress: new loopback service, guarded Nginx reload.
The original hook, owner grants, signing secret and test service are untouched.
"""

import argparse, datetime, hashlib, http.client, json, os, pathlib, re, socket, stat, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from vps_nginx import Guard, plan_routes, atomic_write, rollback_routes

ROOT = pathlib.Path(__file__).resolve().parent
APP = pathlib.Path("/opt/kanus-model-pipeline")
UNIT = pathlib.Path("/etc/systemd/system/kanus-model-pipeline.service")
SERVICE = "kanus-model-pipeline.service"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise Guard("redirect_refused")


OPENER = urllib.request.build_opener(NoRedirect)


def command(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if result.returncode:
        raise Guard("command_failed_" + pathlib.Path(args[0]).name)
    return result.stdout.strip()


def get(url, credential=None, limit=65536, timeout=20):
    headers = {"Accept": "application/json"}
    if credential:
        headers["Authorization"] = "Bearer " + credential
    try:
        response = OPENER.open(
            urllib.request.Request(url, headers=headers), timeout=timeout
        )
    except urllib.error.HTTPError as error:
        response = error
    try:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise Guard("response_too_large")
        return response.code, response.headers, data
    finally:
        response.close()


def managed_origin(value):
    parsed = urllib.parse.urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not parsed.hostname.endswith(".run.app")
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in ("", "/")
        or parsed.port is not None
    ):
        raise Guard("verified_cloud_run_origin_required")
    return value.rstrip("/")


def ready(value, source):
    return (
        value.get("protocol") == "kanus-go-managed-v1"
        and value.get("role") == "commerce"
        and value.get("source_sha256") == source
        and all(
            value.get(k) is True
            for k in [
                "ready",
                "adapter_available",
                "policy_matches",
                "watchdog_fresh",
                "quiescent",
                "discard_opt_in",
            ]
        )
    )


def owner_credential():
    path = pathlib.Path("/var/lib/kanus-operator-proxy/operator-grants.json")
    if path.stat().st_size > 4 << 20:
        raise Guard("grant_store_too_large")
    state = json.loads(path.read_bytes())
    if state.get("format") != "KANUS_OPERATOR_GRANTS_V1":
        raise Guard("owner_store_format_not_verified")
    now = datetime.datetime.now(datetime.timezone.utc)
    valid = []
    for grant in state.get("grants", {}).values():
        if grant.get("revoked") or grant.get("unlimited") is not True:
            continue
        expiry = grant.get("expires")
        if (
            expiry
            and datetime.datetime.fromisoformat(expiry.replace("Z", "+00:00")) <= now
        ):
            continue
        if re.fullmatch("[0-9a-f]{32}", grant.get("id", "")):
            valid.append(grant)
    if not valid:
        raise Guard("no_active_owner_license")
    identifier = max(
        valid,
        key=lambda item: datetime.datetime.fromisoformat(
            item["created"].replace("Z", "+00:00")
        ),
    )["id"]
    connection = http.client.HTTPConnection("operator.local", timeout=5)
    connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.sock.settimeout(5)
    connection.sock.connect("/run/kanus-operator-proxy/admin.sock")
    try:
        connection.request(
            "POST",
            "/show",
            body=json.dumps({"id": identifier}),
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        body = response.read(16385)
        if response.status != 200 or len(body) > 16384:
            raise Guard("private_owner_lookup_failed")
        credential = json.loads(body).get("license", "")
        if (
            not credential.startswith("us1.")
            or len(credential) > 4096
            or any(c.isspace() for c in credential)
        ):
            raise Guard("invalid_private_owner_response")
        return credential
    finally:
        connection.close()


def unit_bytes(binary, origin, model):
    if not re.fullmatch("[A-Za-z0-9._/-]+", model):
        raise Guard("model_name_not_unit_safe")
    return f"""# KANUS_MODEL_PIPELINE_V1 -- public configuration only
[Unit]
Description=KAN.US managed model transport
After=network.target kanus-operator-proxy.service
Requires=kanus-operator-proxy.service
[Service]
Type=simple
User=uslic
Group=uslic
ExecStart={binary} --listen=127.0.0.1:8791 --legacy=http://127.0.0.1:8790 --managed-origin={origin} --model={model}
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
Restart=on-failure
RestartSec=3
TimeoutStopSec=25
[Install]
WantedBy=multi-user.target
""".encode()


def models_check(base, credential, model, marker=False):
    status, headers, body = get(base + "/v1/models", credential)
    if status != 200 or (marker and headers.get("X-KANUS-Model-Pipeline") != "v1"):
        raise Guard("model_metadata_route_not_verified")
    listing = json.loads(body)
    if not any(
        item.get("id") == model
        for item in listing.get("data", [])
        if isinstance(item, dict)
    ):
        raise Guard("verified_model_not_in_listing")


def model_smoke(credential, model):
    payload = json.dumps(
        {
            "model": model,
            "stream": True,
            "max_tokens": 512,
            "messages": [
                {"role": "user", "content": "Yanıtın yalnız KANUS_MODEL_OK olsun."}
            ],
        }
    ).encode()
    request = urllib.request.Request(
        "https://api.kanus.org/v1/chat/completions",
        data=payload,
        method="POST",
        headers={
            "Authorization": "Bearer " + credential,
            "Content-Type": "application/json",
        },
    )
    started = time.monotonic()
    output = []
    finished = False
    done = False
    received = 0
    last_note = started
    print(
        "MODEL_TEST_RUNNING: controlled lease request; cold preparation may take several minutes.",
        flush=True,
    )
    with OPENER.open(request, timeout=1250) as response:
        if response.code != 200 or "text/event-stream" not in response.headers.get(
            "Content-Type", ""
        ):
            raise Guard("model_stream_not_accepted")
        while True:
            raw = response.readline(65537)
            if not raw:
                break
            received += len(raw)
            if received > 256 << 10 or len(raw) > 64 << 10:
                raise Guard("model_stream_bounds")
            if time.monotonic() - started > 1220:
                raise Guard("model_test_deadline")
            if time.monotonic() - last_note >= 10:
                print(
                    "MODEL_TEST_PENDING: server stream active; model completion not yet verified.",
                    flush=True,
                )
                last_note = time.monotonic()
            line = raw.decode(errors="strict").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                done = True
                break
            value = json.loads(data)
            if value.get("error"):
                raise Guard("managed_model_reported_failure")
            choices = value.get("choices", [])
            if len(choices) > 1:
                raise Guard("unexpected_model_choices")
            for choice in choices:
                if choice.get("index") != 0:
                    raise Guard("unexpected_model_choice")
                content = choice.get("delta", {}).get("content", "")
                if not isinstance(content, str) or (finished and content):
                    raise Guard("unexpected_model_delta")
                output.append(content)
                reason = choice.get("finish_reason")
                if reason is not None:
                    if reason != "stop":
                        raise Guard("model_did_not_finish_normally")
                    finished = True
    if not (done and finished and "KANUS_MODEL_OK" in "".join(output)):
        raise Guard("real_model_response_not_verified")
    print(
        json.dumps(
            {
                "model_test": "PASS",
                "scope": "Public HTTPS -> Go owner authority -> managed resource lease -> actual model SSE",
                "finish_reason": "stop",
                "done": True,
                "expected_marker_present": True,
                "response_bytes": received,
                "native_windows": "NOT TESTED",
                "project_creation": "NOT TESTED",
            }
        ),
        flush=True,
    )


def panel_project_test():
    result = subprocess.run(
        [sys.executable, str(ROOT / "panel_project_smoke.py")], timeout=1350
    )
    if result.returncode:
        raise Guard("panel_project_test_not_completed")


def prepared_installation(binary, unit):
    if (
        not APP.exists()
        and not UNIT.exists()
        and not APP.is_symlink()
        and not UNIT.is_symlink()
    ):
        return False
    destination = APP / "kanus-model-pipeline"
    for path, directory in [(APP, True), (UNIT, False), (destination, False)]:
        if path.is_symlink() or not path.exists():
            raise Guard("existing_pipeline_artifacts_not_verified")
        st = path.stat()
        kind_ok = stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)
        if st.st_uid != 0 or st.st_mode & 0o022 or not kind_ok:
            raise Guard("existing_pipeline_artifact_permissions")
    if set(p.name for p in APP.iterdir()) != {"kanus-model-pipeline"}:
        raise Guard("unexpected_existing_pipeline_files")
    if (
        destination.stat().st_size != len(binary)
        or UNIT.stat().st_size != len(unit)
        or destination.read_bytes() != binary
        or UNIT.read_bytes() != unit
    ):
        raise Guard("existing_pipeline_artifacts_differ_do_not_overwrite")
    active = command(["systemctl", "show", SERVICE, "-p", "ActiveState", "--value"])
    pid = command(["systemctl", "show", SERVICE, "-p", "MainPID", "--value"])
    enabled = command(["systemctl", "show", SERVICE, "-p", "UnitFileState", "--value"])
    if active not in ("inactive", "failed") or pid != "0" or enabled != "disabled":
        raise Guard("existing_pipeline_not_a_stopped_disabled_preparation")
    return True


def await_public_health():
    started = time.monotonic()
    last = {"http_status": None, "body_ok": False, "pipeline_marker_matches": False}
    for attempt in range(30):
        if time.monotonic() - started >= 30:
            break
        try:
            status, headers, body = get(
                "https://api.kanus.org/healthz?kanus_pipeline_probe="
                + str(time.time_ns()),
                timeout=2,
            )
            last = {
                "http_status": status,
                "body_ok": body.strip() == b"ok",
                "pipeline_marker_matches": headers.get("X-KANUS-Model-Pipeline")
                == "v1",
            }
            if status == 200 and last["body_ok"] and last["pipeline_marker_matches"]:
                return
        except Exception:
            last = {
                "http_status": None,
                "body_ok": False,
                "pipeline_marker_matches": False,
            }
        if attempt in (4, 14):
            print(
                json.dumps({"public_route": "WAITING_FOR_VERIFICATION", **last}),
                flush=True,
            )
        time.sleep(0.5)
    print(
        json.dumps(
            {
                "public_route": "NOT_VERIFIED",
                **last,
                "raw_body_and_headers": "suppressed",
            }
        ),
        flush=True,
    )
    raise Guard("public_pipeline_health_not_verified")


def install(origin, skip_model_test=False):
    if os.geteuid() != 0 or not sys.stdout.isatty():
        raise Guard("root_interactive_terminal_required")
    if os.uname().machine != "x86_64":
        raise Guard("linux_amd64_required")
    origin = managed_origin(origin)
    manifest = json.loads((ROOT / "vps-manifest.json").read_text())
    model = manifest["model"]
    source = manifest["cloud_source_sha256"]
    binary_source = ROOT / manifest["binary"]
    binary = binary_source.read_bytes()
    if hashlib.sha256(binary).hexdigest() != manifest[
        "binary_sha256"
    ] or not binary.startswith(b"\x7fELF"):
        raise Guard("binary_hash_mismatch")
    destination = APP / "kanus-model-pipeline"
    expected_unit = unit_bytes(destination, origin, model)
    prepared = prepared_installation(binary, expected_unit)
    for name in ["us-license-hook.service", "kanus-operator-proxy.service"]:
        if command(["systemctl", "is-active", name]) != "active":
            raise Guard("existing_license_service_not_active")
    if (
        command(
            [
                "systemctl",
                "show",
                "kanus-operator-proxy.service",
                "-p",
                "User",
                "--value",
            ]
        )
        != "uslic"
    ):
        raise Guard("existing_user_not_verified")
    status, headers, body = get("http://127.0.0.1:8790/healthz")
    if (
        status != 200
        or body.strip() != b"ok"
        or headers.get("X-KANUS-Operator-Proxy") != "v1"
    ):
        raise Guard("existing_hook_health_not_verified")
    status, _, body = get(origin + "/kanus-go/ready")
    if status != 200 or not ready(json.loads(body), source):
        raise Guard("managed_runtime_readiness_gate_failed")
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", 8791))
    routes = plan_routes(pathlib.Path("/etc/nginx"))
    command(["nginx", "-t"])
    credential = owner_credential()
    status, _, body = get("http://127.0.0.1:8790/v1/credits/status", credential)
    policy = json.loads(body)
    if (
        status != 200
        or policy.get("valid") is not True
        or policy.get("unlimited") is not True
    ):
        raise Guard("owner_license_not_verified")
    backup = pathlib.Path("/var/backups/kanus-model-pipeline") / datetime.datetime.now(
        datetime.timezone(datetime.timedelta(hours=3))
    ).strftime("%Y%m%dT%H%M%S%z")
    backup.mkdir(parents=True, mode=0o700)
    os.chmod(backup.parent, 0o700)
    saved = {}
    changed = []
    started = False
    try:
        for index, (path, (old, new)) in enumerate(routes.items()):
            st = path.stat()
            if st.st_uid != 0 or st.st_mode & 0o022 or path.read_bytes() != old:
                raise Guard("route_ownership_or_concurrent_change")
            saved[path] = (old, new, st)
            snapshot = backup / ("route-" + str(index) + ".conf")
            snapshot.write_bytes(old)
            snapshot.chmod(0o600)
        if prepared:
            print(
                "RESUMING_VERIFIED_PREPARATION: identical stopped/disabled pipeline artifacts; no file overwrite.",
                flush=True,
            )
        else:
            APP.mkdir(mode=0o755)
            atomic_write(destination, binary, 0o755)
            atomic_write(UNIT, expected_unit, 0o644)
        command(["systemctl", "daemon-reload"])
        command(["systemctl", "start", SERVICE])
        started = True
        for attempt in range(30):
            try:
                status, headers, body = get("http://127.0.0.1:8791/healthz", timeout=2)
                if (
                    status == 200
                    and body.strip() == b"ok"
                    and headers.get("X-KANUS-Model-Pipeline") == "v1"
                ):
                    break
            except Exception:
                pass
            time.sleep(0.2)
        else:
            raise Guard("new_loopback_pipeline_not_healthy")
        models_check("http://127.0.0.1:8791", credential, model, True)
        for path, (old, new, st) in saved.items():
            if path.read_bytes() != old:
                raise Guard("concurrent_route_change")
            changed.append(path)
            atomic_write(path, new, stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid)
        command(["nginx", "-t"])
        command(["systemctl", "reload", "nginx"])
        await_public_health()
        models_check("https://api.kanus.org", credential, model, True)
        status, _, _ = get("https://api.kanus.org/v1/models")
        if status != 401:
            raise Guard("unauthorized_model_access_changed")
        command(["systemctl", "enable", SERVICE])
    except Exception as error:
        restored = rollback_routes(saved, changed)
        if changed and restored:
            try:
                command(["nginx", "-t"])
                command(["systemctl", "reload", "nginx"])
            except Exception:
                restored = False
        if started and restored:
            try:
                command(["systemctl", "stop", SERVICE])
            except Exception:
                restored = False
        print(
            json.dumps(
                {
                    "installation": "FAILED",
                    "nginx_restored": restored,
                    "backup": str(backup),
                    "reason": (
                        str(error)
                        if isinstance(error, Guard)
                        else "private_details_suppressed"
                    ),
                }
            ),
            file=sys.stderr,
            flush=True,
        )
        raise Guard("pipeline_installation_not_completed") from None
    print(
        "VPS_PIPELINE_CONNECTED: old license services remain running; public metadata and unauthorized denial verified.",
        flush=True,
    )
    if skip_model_test:
        print(
            "Real model request NOT TESTED; no wake requested by this installer.",
            flush=True,
        )
    else:
        model_smoke(credential, model)
        panel_project_test()
    credential = ""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--managed-origin", required=True)
    parser.add_argument("--skip-model-test", action="store_true")
    args = parser.parse_args()
    install(args.managed_origin, args.skip_model_test)


if __name__ == "__main__":
    try:
        main()
    except Guard as error:
        print("PIPELINE_BLOCKED: " + str(error), file=sys.stderr)
        sys.exit(1)
    except Exception:
        print(
            "PIPELINE_BLOCKED: installation_or_model_error; private details suppressed",
            file=sys.stderr,
        )
        sys.exit(1)
