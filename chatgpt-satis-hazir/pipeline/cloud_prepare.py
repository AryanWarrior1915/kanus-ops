"""Cloud Shell deployment into existing services only; no VM start command.
The GPU may start later only through an authorized model request and the existing
lease controller. No account seed, payment, new secret, IAM grant, or BOOT6 run.
"""

import contextlib, datetime, hashlib, json, os, pathlib, re, shutil, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request
import registry_publish
from cloud.apply_daily_runtime_policy import PolicyPatchError, patch_source
from cloud.apply_runtime_profile import patch_runtime_source
from cloud.apply_request_window import patch_request_window_source
from cloud.apply_daily_starts_policy import patch_daily_starts_source

PROJECT = "project-27082a40-6083-4952-9db"
ZONE = "europe-west4-b"
REGION = "europe-west4"
INSTANCE = "ds-a100"
MODEL = "deepseek-v4.1-flash"
CURRENT_NO_STARTS_SOURCE = "7997257bb4961b6f8a4a9fbdafbca1a9e607896fdb07d2b4efd00396273338cf"
CURRENT_RUNTIME_SOURCE = "1e2bb68566f5a8877c6c6c6ab810164004faa7c2e6ed2aaec02d0407e27d9e90"
ROOT = pathlib.Path(__file__).resolve().parent


class Blocked(Exception):
    pass


def execute(args, timeout=60, environment=None):
    tool = pathlib.Path(args[0]).name
    stage = tool
    if tool == "docker" and len(args) > 1:
        stage += ":" + args[1]
        print("DOCKER_STEP: " + args[1], flush=True)
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, env=environment
        )
    except subprocess.TimeoutExpired:
        raise Blocked(stage + ":TIMEOUT") from None
    if result.returncode:
        private_error = (result.stdout + "\n" + result.stderr).lower()
        docker_reasons = (
            [
                (
                    "daily_policy_blocked: runtime_method_identity_mismatch",
                    "RUNTIME_METHOD_IDENTITY_MISMATCH",
                ),
                (
                    "daily_policy_blocked: source_not_verified",
                    "RUNTIME_SOURCE_NOT_VERIFIED",
                ),
                ("cannot connect to the docker daemon", "DAEMON_UNAVAILABLE"),
                ("permission denied while trying to connect", "DAEMON_ACCESS_DENIED"),
                ("error getting credentials", "CREDENTIAL_HELPER_FAILED"),
                ("executable file not found", "EXECUTABLE_UNAVAILABLE"),
                ("no space left on device", "DISK_FULL"),
                ("unauthorized", "REGISTRY_UNAUTHORIZED"),
                ("unauthenticated", "REGISTRY_UNAUTHORIZED"),
                ("authentication required", "REGISTRY_AUTH_REQUIRED"),
                ("denied", "ACCESS_DENIED"),
                ("manifest unknown", "IMAGE_MANIFEST_UNAVAILABLE"),
                ("no matching manifest", "IMAGE_PLATFORM_UNAVAILABLE"),
                ("not found", "RESOURCE_NOT_FOUND"),
                ("tls handshake timeout", "REGISTRY_TLS_TIMEOUT"),
                ("i/o timeout", "NETWORK_TIMEOUT"),
                ("no such host", "DNS_UNAVAILABLE"),
                ("internal server error", "REGISTRY_TRANSIENT"),
                ("service unavailable", "REGISTRY_TRANSIENT"),
                ("too many requests", "REGISTRY_THROTTLED"),
                ("connection reset", "NETWORK_TRANSIENT"),
                ("connection refused", "NETWORK_CONNECTION_REFUSED"),
                ("immutable", "REGISTRY_IMMUTABLE_TAG"),
                ("insufficient_scope", "REGISTRY_SCOPE_REJECTED"),
            ]
            if tool in ("docker", "crane")
            else []
        )
        reason = next(
            (
                code
                for code in [
                    "PERMISSION_DENIED",
                    "NOT_FOUND",
                    "UNAUTHENTICATED",
                    "RESOURCE_EXHAUSTED",
                ]
                if code.lower() in private_error
            ),
            next(
                (code for phrase, code in docker_reasons if phrase in private_error),
                "COMMAND_FAILED",
            ),
        )
        if tool == "docker":
            statuses = sorted(
                set(
                    re.findall(
                        r"(?:http(?:/\d(?:\.\d)?)?\s+|status(?:\s+code)?[ :=]+)([45]\d{2})\b",
                        private_error,
                    )
                )
            )
            if reason == "COMMAND_FAILED" and any(
                s in statuses for s in ("500", "502", "503", "504")
            ):
                reason = "REGISTRY_TRANSIENT"
            print(
                json.dumps(
                    {
                        "docker_operation": args[1],
                        "exit_code": result.returncode,
                        "reason": reason,
                        "http_status_codes": statuses,
                        "raw_error": "suppressed",
                    }
                ),
                flush=True,
            )
        raise Blocked(stage + ":" + reason)
    return result.stdout


def gcloud(args, timeout=60):
    environment = os.environ.copy()
    environment.update(
        CLOUDSDK_CORE_DISABLE_FILE_LOGGING="true",
        CLOUDSDK_CORE_DISABLE_USAGE_REPORTING="true",
        CLOUDSDK_COMPONENT_MANAGER_DISABLE_UPDATE_CHECK="true",
        CLOUDSDK_CORE_DISABLE_PROMPTS="true",
    )
    format_args = (
        [] if any(arg.startswith("--format=") for arg in args) else ["--format=json"]
    )
    return execute(
        ["gcloud", *args, "--project=" + PROJECT, "--quiet", *format_args],
        timeout,
        environment,
    )


def cloud_json(args, timeout=60):
    return json.loads(gcloud(args, timeout))


def service(name):
    return cloud_json(["run", "services", "describe", name, "--region=" + REGION])


def active_revision(description):
    traffic = [
        entry
        for entry in description.get("status", {}).get("traffic", [])
        if entry.get("percent", 0) > 0
    ]
    if (
        len(traffic) != 1
        or traffic[0].get("percent") != 100
        or not traffic[0].get("revisionName")
    ):
        raise Blocked("existing_traffic_not_single_stable_revision")
    return traffic[0]["revisionName"]


def pinned_image(revision):
    image = revision.get("status", {}).get("imageDigest", "")
    if "@sha256:" not in image or not re.fullmatch(
        r"[A-Za-z0-9._/-]+@sha256:[0-9a-f]{64}", image
    ):
        raise Blocked("immutable_base_image_not_verified")
    host = image.split("/")[0]
    if not (
        host.endswith(".gcr.io") or host == "gcr.io" or host.endswith("-docker.pkg.dev")
    ):
        raise Blocked("unexpected_registry")
    return image


def public_invoker(policy):
    return any(
        binding.get("role") == "roles/run.invoker"
        and "allUsers" in binding.get("members", [])
        for binding in policy.get("bindings", [])
    )


def valid_scheduler(job, watchdog_url):
    target = job.get("httpTarget", {})
    return (
        job.get("state") == "ENABLED"
        and job.get("schedule") == "* * * * *"
        and target.get("httpMethod") == "POST"
        and target.get("uri") == watchdog_url.rstrip("/") + "/internal/reconcile"
        and bool(target.get("oidcToken"))
    )


def valid_commerce_probes(container):
    for field in ("startupProbe", "livenessProbe"):
        probe = container.get(field, {})
        if "httpGet" in probe and probe["httpGet"].get("path") not in (
            "/health",
            "/healthz",
            "/ready",
            "/readyz",
        ):
            return False
    return True


def safe_vm(vm):
    if (
        vm.get("name") != INSTANCE
        or not vm.get("zone", "").endswith("/zones/" + ZONE)
        or not str(vm.get("id", "")).isdigit()
    ):
        raise Blocked("vm_identity_not_verified")
    if vm.get("status") != "TERMINATED":
        raise Blocked("worker_not_stopped_do_not_interrupt_existing_work")
    return {
        "name": vm["name"],
        "id": str(vm["id"]),
        "status": vm["status"],
        "zone": ZONE,
    }


def wait_native_worker_stopped(timeout=720):
    """Observe natural idle shutdown only; never send a provider action."""
    started=time.monotonic()
    while True:
        vm=cloud_json(['compute','instances','describe',INSTANCE,'--zone='+ZONE,
                       '--format=json(name,id,status,zone)'])
        if (vm.get('name')!=INSTANCE or str(vm.get('id'))!='6979174631840438511'
            or not vm.get('zone','').endswith('/zones/'+ZONE)):
            raise Blocked('native_wait_vm_identity_changed')
        if vm.get('status')=='TERMINATED':return safe_vm(vm)
        if vm.get('status') not in ('RUNNING','STOPPING','STAGING','PROVISIONING','REPAIRING'):
            raise Blocked('native_wait_vm_state_unverified')
        elapsed=time.monotonic()-started
        if elapsed>=timeout:raise Blocked('worker_still_active_no_vm_action_sent')
        print(json.dumps({'native_cloud_waiting_for_natural_idle':vm['status'],
                          'elapsed_seconds':int(elapsed),'vm_action_sent':False}),flush=True)
        time.sleep(min(30,timeout-elapsed))


def verify_bundle():
    manifest = json.loads((ROOT / "bundle-manifest.json").read_text())
    for name, digest in manifest["files"].items():
        path = ROOT / name
        if (
            not path.resolve().is_relative_to(ROOT)
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest
        ):
            raise Blocked("bundle_hash_mismatch")
    return manifest["source_sha256"]


@contextlib.contextmanager
def service_proxy(name, tag=None):
    with socket.socket() as allocation:
        allocation.bind(("127.0.0.1", 0))
        port = allocation.getsockname()[1]
    args = [
        "gcloud",
        "run",
        "services",
        "proxy",
        name,
        "--region=" + REGION,
        "--project=" + PROJECT,
        "--port=" + str(port),
        "--quiet",
        "--verbosity=error",
    ]
    if tag:
        args.append("--tag=" + tag)
    env = os.environ.copy()
    env.update(
        CLOUDSDK_CORE_DISABLE_FILE_LOGGING="true",
        CLOUDSDK_CORE_DISABLE_USAGE_REPORTING="true",
    )
    process = subprocess.Popen(
        args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env
    )
    try:
        for attempt in range(60):
            if process.poll() is not None:
                raise Blocked("authenticated_service_proxy_unavailable")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.1):
                    break
            except OSError:
                time.sleep(0.5)
        else:
            raise Blocked("service_proxy_timeout")
        yield "http://127.0.0.1:" + str(port)
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def get_ready(origin):
    try:
        with urllib.request.urlopen(origin + "/kanus-go/ready", timeout=15) as response:
            body = response.read(8193)
    except urllib.error.HTTPError as error:
        body = error.read(8193)
    if len(body) > 8192:
        raise Blocked("readiness_response_too_large")
    try:
        return json.loads(body)
    except Exception:
        raise Blocked("readiness_protocol_unavailable") from None


def ready_gate(value, role, source, daily_runtime_enforced=True, runtime_profile=False, native_output_context=False, output_recovery=False, request_window=False, disable_daily_starts=False, provider_start_guard=False):
    required = (
        "adapter_available",
        "policy_matches",
        "watchdog_fresh",
        "quiescent",
        "discard_opt_in",
        "ready",
    )
    return (
        value.get("protocol") == "kanus-go-managed-v1"
        and value.get("role") == role
        and value.get("source_sha256") == source
        and value.get("daily_runtime_enforced", True) is daily_runtime_enforced
        and value.get("daily_starts_enforced", True) is (not disable_daily_starts)
        and (not provider_start_guard or value.get("provider_start_guard_verified")is True)
        and (not runtime_profile or (value.get("max_uptime")==3600 and value.get("idle")==600 and value.get("runtime_profile_verified") is True))
        and (not native_output_context or (value.get('native_output_policy_enabled') is True and value.get('native_adapter_verified') is True))
        and (not output_recovery or (value.get('output_recovery_enabled') is True and value.get('output_recovery_adapter_verified') is True))
        and (not request_window or (value.get('request_window_seconds') == 1200 and value.get('request_window_verified') is True))
        and all(value.get(key) is True for key in required)
    )


def image_target(base, role, source):
    return base.split("@", 1)[0] + ":kanus-go-" + role + "-" + source[:12]


def push_image(image, environment):
    transient = {
        "REGISTRY_TRANSIENT",
        "REGISTRY_THROTTLED",
        "NETWORK_TRANSIENT",
        "REGISTRY_TLS_TIMEOUT",
        "NETWORK_TIMEOUT",
    }
    for attempt in range(1, 4):
        try:
            return execute(
                ["docker", "push", image], timeout=600, environment=environment
            )
        except Blocked as error:
            if str(error).endswith(":NETWORK_CONNECTION_REFUSED"):
                print(
                    "Docker push connection refused; relaying the same built image through shell HTTPS with the existing identity.",
                    flush=True,
                )
                try:
                    return registry_publish.publish(image, environment, execute)
                except registry_publish.PublishError as relay_error:
                    raise Blocked(str(relay_error)) from None
            if str(error).rsplit(":", 1)[-1] not in transient or attempt == 3:
                raise
            print(
                json.dumps(
                    {
                        "registry_push": "RETRY_PENDING",
                        "attempt": attempt,
                        "limit": 3,
                        "traffic_changed_by_retry": False,
                    }
                ),
                flush=True,
            )
            time.sleep(5 * attempt)


def deploy_candidate(
    name,
    role,
    source,
    vm,
    base,
    environment,
    diagnostics_only=False,
    disable_daily_runtime=False,
    runtime_profile=False,
    native_output_context=False,
    output_recovery=False,
    request_window=False,
    disable_daily_starts=False,
    provider_start_guard=False,
):
    with tempfile.TemporaryDirectory(prefix="kanus-pipeline-image-") as temporary:
        directory = pathlib.Path(temporary)
        for filename in [
            "Dockerfile",
            "kanus_go_bridge.py",
            "lease_observation.py",
            "gce_start_guard.py",
            "provider_native_output.py",
            "provider_output_recovery.py",
            "gunicorn.conf.py",
            "apply_daily_runtime_policy.py",
        ]:
            shutil.copy2(ROOT / "cloud" / filename, directory / filename)
        target = {
            "project": PROJECT,
            "zone": ZONE,
            "instance": INSTANCE,
            "instance_id": vm["id"],
            "model": MODEL,
            "role": role,
            "source_sha256": source,
            "isolated_tag_only": role == "commerce",
        }
        if diagnostics_only:
            if role != "commerce":
                raise Blocked("diagnostic_candidate_requires_commerce")
            target["diagnostics_only"] = True
        if disable_daily_runtime:
            target["daily_runtime_enforced"] = False
        if disable_daily_starts:
            target['daily_starts_enforced']=False
        if runtime_profile:
            target["runtime_profile"]="60-10"
        if native_output_context:
            if role!='commerce':raise Blocked('native_output_requires_commerce')
            target['native_output_context']=True
        if output_recovery:
            if role!='commerce' or native_output_context:raise Blocked('recovery_requires_separate_commerce_policy')
            target['output_recovery']=True
        if request_window:
            if role != 'commerce' or not runtime_profile or not output_recovery:
                raise Blocked('request_window_requires_recovery_commerce')
            target['request_window_seconds'] = 1200
        if provider_start_guard:
            if role!='commerce' or not (runtime_profile and request_window and output_recovery and disable_daily_starts):
                raise Blocked('provider_guard_requires_current_commerce_policy')
            target['provider_start_guard']=True
        (directory / "kanus_go_target.json").write_text(json.dumps(target))
        execute(["docker", "pull", base], timeout=600, environment=environment)
        inspect = json.loads(
            execute(["docker", "image", "inspect", base], environment=environment)
        )[0]["Config"]
        if inspect.get("WorkingDir") != "/app":
            raise Blocked("base_image_working_directory_changed")
        # Do not replace any preexisting Gunicorn configuration or unknown server.
        probe = known_base_probe(role)
        present = execute(
            ["docker", "run", "--rm", "--entrypoint", "python", base, "-c", probe],
            environment=environment,
        ).strip()
        if present not in ("ABSENT", "VERIFIED_KANUS_BASE"):
            raise Blocked("existing_gunicorn_config_requires_review")
        # Preserve the inherited runtime user. Prepare the verified public code in
        # the local build context; Docker COPY installs it without RUN/write access
        # under the base image's unprivileged USER.
        probe_source = "import pathlib,sys; b=pathlib.Path('/app/inference_lifecycle.py').read_bytes(); len(b)<=262144 or sys.exit('runtime_source_bounds'); sys.stdout.buffer.write(b)"
        original_controller = execute(
            [
                "docker",
                "run",
                "--rm",
                "--entrypoint",
                "python",
                base,
                "-c",
                probe_source,
            ],
            environment=environment,
        )
        revised_controller = prepare_controller_source(
            original_controller, disable_daily_runtime, runtime_profile, request_window, disable_daily_starts
        )
        (directory / "inference_lifecycle.py").write_text(revised_controller)
        for public_file in directory.iterdir():
            if public_file.is_file():
                public_file.chmod(0o644)
        command = inspect.get("Cmd") or []
        if not command or "gunicorn" not in " ".join(command):
            raise Blocked("existing_wsgi_server_not_verified")
        target_image = image_target(base, role, source)
        execute(
            [
                "docker",
                "build",
                "--pull=false",
                "--build-arg",
                "BASE_IMAGE=" + base,
                "--tag",
                target_image,
                str(directory),
            ],
            timeout=600,
            environment=environment,
        )
        if native_output_context or output_recovery:
            guard_script="import sys,json; sys.path.insert(0,'/app'); from provider_native_output import source_guard_smoke; result=source_guard_smoke(); "
            if output_recovery:guard_script+="from provider_output_recovery import RecoveryResponse,recovery_client; result['output_recovery_module_loaded']=True; "
            if provider_start_guard:guard_script+="import hashlib,pathlib; from gce_start_guard import PROVIDER_SHA256; result['gce_provider_source_guard']=hashlib.sha256(pathlib.Path('/app/gce_provider.py').read_bytes()).hexdigest()==PROVIDER_SHA256; "
            guard_script+="print(json.dumps(result))"
            guard=json.loads(execute(
                ['docker','run','--rm','--pull=never','--network=none','--read-only','--cap-drop=ALL',
                 '--security-opt=no-new-privileges','--user=10001:10001','--entrypoint','python',target_image,
                 '-I','-B','-c',guard_script],
                environment=environment))
            print(json.dumps(guard),flush=True)
            if guard.get('native_source_guard')is not True or (output_recovery and guard.get('output_recovery_module_loaded')is not True) or (provider_start_guard and guard.get('gce_provider_source_guard')is not True):
                raise Blocked('native_adapter_source_coupling_not_verified')
        push_image(target_image, environment)
        tag = "kanus-go-" + source[:10]
        suffix = "go-" + role + "-" + source[:10]
        gcloud(
            [
                "run",
                "deploy",
                name,
                "--region=" + REGION,
                "--image=" + target_image,
                "--no-traffic",
                "--tag=" + tag,
                "--revision-suffix=" + suffix,
                *(["--timeout=" + str(commerce_timeout(request_window))] if role == "commerce" else []),
            ],
            timeout=600,
        )
        description = service(name)
        entries = [
            item
            for item in description.get("status", {}).get("traffic", [])
            if item.get("tag") == tag
        ]
        if (
            len(entries) != 1
            or not entries[0].get("url")
            or not entries[0].get("revisionName")
        ):
            raise Blocked("candidate_revision_not_verified")
        with service_proxy(name, tag) as proxy:
            ready = get_ready(proxy)
        if not ready_gate(
            ready, role, source, daily_runtime_enforced=not disable_daily_runtime, runtime_profile=runtime_profile, native_output_context=native_output_context, output_recovery=output_recovery, request_window=request_window, disable_daily_starts=disable_daily_starts, provider_start_guard=provider_start_guard
        ):
            print(
                json.dumps(
                    {
                        "candidate": name,
                        "gate": "BLOCKED",
                        "readiness": {
                            key: ready.get(key)
                            for key in [
                                "adapter_available",
                                "policy_matches",
                                "watchdog_fresh",
                                "quiescent",
                                "discard_opt_in",
                                "role",
                                "ready",
                            ]
                        },
                    }
                ),
                flush=True,
            )
            raise Blocked("candidate_runtime_guard_failed")
        return entries[0]


def commerce_timeout(request_window=False):
    return 1800 if request_window else 1200


def prepare_controller_source(original, disable_daily_runtime, runtime_profile=False, request_window=False, disable_daily_starts=False):
    if disable_daily_starts and (not disable_daily_runtime or not runtime_profile):
        raise Blocked("daily_starts_requires_verified_runtime_profile")
    if request_window and (not disable_daily_runtime or not runtime_profile):
        raise Blocked("request_window_requires_60_10_profile")
    import ast

    if len(original.encode()) > 262144:
        raise Blocked("runtime_source_bounds")
    tree = ast.parse(original)
    # Refuse inline sensitive assignments rather than copying credential values
    # into a build context. Runtime environment values are never read here.
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            value = node.value
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if (
                isinstance(value, ast.Constant)
                and isinstance(value.value, str)
                and value.value
                and any(
                    isinstance(t, ast.Name)
                    and re.search(
                        r"(secret|token|password|credential|api_key)", t.id, re.I
                    )
                    for target in targets
                    for t in ast.walk(target)
                )
            ):
                raise Blocked("inline_sensitive_runtime_source_refused")
    if runtime_profile and hashlib.sha256(original.encode()).hexdigest() in (
        "c23ff1bfefc6271bd9069cc021f8758c339a315501fd36995fc38ed2bafb1089",
        "9b6728c293c9bc2e6996cd838c7ae4914840f20164ed034137227d1122883b27",
        "bcdf2524ab1f49e164e017dd9f870d6b790e6fdf990ce34bd17a678e955257a6",
        'cac8df35345853bd917f12ff7a7c4442fb47c868842a4f724826f1f25ae13432',
        '1f1887114afe936eb201bc2c4bcf59589d949e093bae3e62d3dfddddab93c8e9',
    ):
        reference=(ROOT/"cloud/reference/inference_lifecycle.py").read_text()
        if hashlib.sha256(reference.encode()).hexdigest()!="9e141f0a7caa98ad0730c43c9f9ab4e1c6b9263a101b1a42b69f289032b7f693":
            raise Blocked("reference_controller_identity_mismatch")
        original=reference
    if not disable_daily_runtime:
        return original
    try:
        result = patch_source(original)
        if runtime_profile:
            result=patch_runtime_source(result)
        if request_window:
            result=patch_request_window_source(result)
        if disable_daily_starts:
            result=patch_daily_starts_source(result)
    except PolicyPatchError as error:
        raise Blocked("daily_policy:" + str(error)) from None
    print(
        json.dumps(
            {
                "daily_runtime_enforced": False,
                "counter_reset": False,
                "runtime_user_changed": False,
                "original_controller_sha256": hashlib.sha256(
                    original.encode()
                ).hexdigest(),
                "patched_controller_sha256": hashlib.sha256(
                    result.encode()
                ).hexdigest(),
            }
        ),
        flush=True,
    )
    return result


def known_base_probe(role):
    return "\n".join(
        [
            "import hashlib,json,pathlib",
            "p=pathlib.Path('/app/gunicorn.conf.py')",
            "ok=False",
            "if p.is_file():",
            " try:",
            "  t=json.loads(pathlib.Path('/app/kanus_go_target.json').read_text())",
            "  ok=hashlib.sha256(p.read_bytes()).hexdigest()=='72a43af89ab947bf4da120ddc28c247b182cf6087ee96fb0cf31796cec745c54' and t.get('source_sha256') in "
            + repr(('8007d7e86455162e76990e13f006cd004c7558b4ae136396dd19e0e9c0786753','90d0ec056f3c22e69a2a42f180286809ad1d868e81afbc502911d1be3d61688d','330f6ae7ef5ab1c7fb03b70536ab33a1648a50188a5944950b91068f02daeb4b',CURRENT_RUNTIME_SOURCE))
            + " and tuple(t.get(k) for k in ('project','zone','instance','instance_id','model','role'))=="
            + repr((PROJECT, ZONE, INSTANCE, "6979174631840438511", MODEL, role)),
            " except Exception: pass",
            "print('ABSENT' if not p.exists() else 'VERIFIED_KANUS_BASE' if ok else 'PRESENT')",
        ]
    )


def main(diagnostics_only=False, disable_daily_runtime=False, runtime_profile=False, native_output_context=False, output_recovery=False, request_window=False, disable_daily_starts=False, provider_start_guard=False):
    if provider_start_guard:
        disable_daily_starts=True
    if disable_daily_starts:
        request_window=True
    if request_window:
        output_recovery=True
    if output_recovery and native_output_context:raise Blocked('output_modes_are_mutually_exclusive')
    if native_output_context or output_recovery:runtime_profile=True
    if runtime_profile:
        disable_daily_runtime=True
    if diagnostics_only and disable_daily_runtime:
        raise Blocked("policy_change_cannot_be_diagnostic_only")
    if not shutil.which("gcloud") or not shutil.which("docker"):
        raise Blocked("existing_gcloud_and_docker_required")
    source = verify_bundle()
    vm = (wait_native_worker_stopped() if native_output_context or output_recovery else safe_vm(
        cloud_json(["compute", "instances", "describe", INSTANCE, "--zone=" + ZONE])
    ))
    descriptions = {name: service(name) for name in ["us-commerce", "us-watchdog"]}
    old = {name: active_revision(value) for name, value in descriptions.items()}
    for name, value in descriptions.items():
        annotations = (
            value.get("spec", {})
            .get("template", {})
            .get("metadata", {})
            .get("annotations", {})
        )
        containers = (
            value.get("spec", {})
            .get("template", {})
            .get("spec", {})
            .get("containers", [])
        )
        if len(containers) != 1:
            raise Blocked("multi_container_service_requires_review")
        if name == "us-commerce" and not valid_commerce_probes(containers[0]):
            raise Blocked("existing_commerce_probe_path_not_supported")
        if any(
            item.get("name") == "GUNICORN_CMD_ARGS" and item.get("value")
            for item in containers[0].get("env", [])
        ):
            raise Blocked("existing_gunicorn_override_requires_review")
    job = cloud_json(
        ["scheduler", "jobs", "describe", "us-idle-watchdog", "--location=" + REGION]
    )
    if not valid_scheduler(job, descriptions["us-watchdog"]["status"]["url"]):
        raise Blocked("existing_watchdog_scheduler_not_verified")
    iam = cloud_json(
        ["run", "services", "get-iam-policy", "us-commerce", "--region=" + REGION]
    )
    if not public_invoker(iam):
        raise Blocked(
            "commerce_existing_public_ingress_unavailable_no_iam_change_attempted"
        )
    if not shutil.which("docker-credential-gcloud"):
        raise Blocked("existing_gcloud_docker_credential_helper_unavailable")
    execute(["docker", "info", "--format={{.ServerVersion}}"], timeout=20)
    revisions = {
        name: cloud_json(
            ["run", "revisions", "describe", revision, "--region=" + REGION]
        )
        for name, revision in old.items()
    }
    bases = {name: pinned_image(value) for name, value in revisions.items()}
    watchdog_changed = False
    new_watchdog = None
    with tempfile.TemporaryDirectory(prefix="kanus-docker-helper-") as docker_config:
        hosts = {base.split("/")[0] for base in bases.values()}
        pathlib.Path(docker_config, "config.json").write_text(
            json.dumps({"credHelpers": {host: "gcloud" for host in hosts}})
        )
        environment = os.environ.copy()
        environment["DOCKER_CONFIG"] = docker_config
        environment.update(
            CLOUDSDK_CORE_DISABLE_FILE_LOGGING="true",
            CLOUDSDK_CORE_DISABLE_USAGE_REPORTING="true",
            CLOUDSDK_CORE_LOG_HTTP="false",
            CLOUDSDK_CORE_DISABLE_PROMPTS="true",
        )
        try:
            existing_watchdog = None
            try:
                with service_proxy("us-watchdog") as proxy:
                    existing_watchdog = get_ready(proxy)
            except Exception:
                pass
            previous_source = (
                "ad303bfe0540e1266074f0656fa99200b9f22fa6e9afcee4f47027a63a06ebeb"
            )
            verified_source = (
                "8007d7e86455162e76990e13f006cd004c7558b4ae136396dd19e0e9c0786753"
            )
            expected_watchdog_source = source
            watchdog_tag = None
            promote_watchdog = False
            if existing_watchdog and any(
                ready_gate(
                    existing_watchdog,
                    "watchdog",
                    known,
                    daily_runtime_enforced=not disable_daily_runtime,
                    runtime_profile=runtime_profile,
                    **({"disable_daily_starts":True} if disable_daily_starts else {}),
                )
                for known in [source, previous_source, verified_source, CURRENT_RUNTIME_SOURCE, CURRENT_NO_STARTS_SOURCE]
            ):
                expected_watchdog_source = existing_watchdog["source_sha256"]
                new_watchdog = old["us-watchdog"]
                since = (
                    datetime.datetime.now(datetime.timezone.utc)
                    - datetime.timedelta(seconds=120)
                ).isoformat()
                print(
                    "Reusing the already verified managed watchdog; no watchdog deployment or traffic change.",
                    flush=True,
                )
            else:
                if diagnostics_only:
                    raise Blocked(
                        "diagnostic_requires_existing_verified_watchdog_no_deployment_attempted"
                    )
                print(
                    "Preparing watchdog candidate; existing traffic is unchanged.",
                    flush=True,
                )
                watchdog = deploy_candidate(
                    "us-watchdog",
                    "watchdog",
                    source,
                    vm,
                    bases["us-watchdog"],
                    environment,
                    **(
                        {"disable_daily_runtime": True} if disable_daily_runtime else {}
                    ),
                    **({"runtime_profile":True} if runtime_profile else {}),
                **({"disable_daily_starts":True} if disable_daily_starts else {}),
                )
                new_watchdog = watchdog["revisionName"]
                watchdog_tag = watchdog["tag"]
                promote_watchdog = True
            print(
                "Preparing commerce candidate; legacy commerce and watchdog traffic are unchanged.",
                flush=True,
            )
            commerce = deploy_candidate(
                "us-commerce",
                "commerce",
                source,
                vm,
                bases["us-commerce"],
                environment,
                **({"diagnostics_only": True} if diagnostics_only else {}),
                **({"disable_daily_runtime": True} if disable_daily_runtime else {}),
                **({"runtime_profile":True} if runtime_profile else {}),
                **({"disable_daily_starts":True} if disable_daily_starts else {}),
                **({'native_output_context':True} if native_output_context else {}),
                **({'output_recovery':True} if output_recovery else {}),
                **({'request_window':True} if request_window else {}),
                **({'provider_start_guard':True} if provider_start_guard else {}),
            )
            if active_revision(service("us-commerce")) != old["us-commerce"]:
                raise Blocked("legacy_commerce_traffic_changed")
            if promote_watchdog:
                if active_revision(service("us-watchdog")) != old["us-watchdog"]:
                    raise Blocked("concurrent_watchdog_traffic_change")
                since = datetime.datetime.now(datetime.timezone.utc).isoformat()
                gcloud(
                    [
                        "run",
                        "services",
                        "update-traffic",
                        "us-watchdog",
                        "--region=" + REGION,
                        "--to-revisions=" + new_watchdog + "=100",
                    ]
                )
                watchdog_changed = True
            print(
                "Waiting for the existing natural Scheduler run; no manual reconcile is triggered.",
                flush=True,
            )
            for attempt in range(18):
                query = (
                    'resource.type="cloud_run_revision" AND resource.labels.service_name="us-watchdog" AND resource.labels.revision_name="'
                    + new_watchdog
                    + '" AND httpRequest.requestMethod="POST" AND httpRequest.requestUrl:"/internal/reconcile" AND httpRequest.status=200 AND timestamp>="'
                    + since
                    + '"'
                )
                logs = cloud_json(
                    [
                        "logging",
                        "read",
                        query,
                        "--limit=1",
                        "--format=json(timestamp,httpRequest.status)",
                    ]
                )
                if logs:
                    break
                time.sleep(10)
            else:
                raise Blocked("natural_watchdog_heartbeat_not_verified")
            with service_proxy("us-watchdog", watchdog_tag) as proxy:
                if not ready_gate(
                    get_ready(proxy),
                    "watchdog",
                    expected_watchdog_source,
                    daily_runtime_enforced=not disable_daily_runtime,
                    runtime_profile=runtime_profile,
                    **({"disable_daily_starts":True} if disable_daily_starts else {}),
                ):
                    raise Blocked("watchdog_runtime_gate_failed")
            if active_revision(service("us-commerce")) != old["us-commerce"]:
                raise Blocked("legacy_commerce_traffic_changed")
            current = safe_vm(
                cloud_json(
                    ["compute", "instances", "describe", INSTANCE, "--zone=" + ZONE]
                )
            )
            print(
                json.dumps(
                    {
                        "cloud_stage": (
                            "DIAGNOSTIC_CANDIDATE_READY"
                            if diagnostics_only
                            else "READY_FOR_VPS_RECOVERY_PREFLIGHT" if output_recovery else "READY_FOR_VPS_NATIVE_PREFLIGHT" if native_output_context else "READY_FOR_VPS_CONNECTION"
                        ),
                        "source_sha256": source,
                        "managed_origin": commerce["url"],
                        "model": MODEL,
                        "watchdog_revision": new_watchdog,
                        "watchdog_source_sha256": expected_watchdog_source,
                        "commerce_tag_revision": commerce["revisionName"],
                        "vm_status": current["status"],
                        "gpu_start_attempted": False,
                        "daily_runtime_enforced": not disable_daily_runtime,
                        "max_uptime": 3600 if runtime_profile else 1800,
                        "idle": 600,
                        "counter_reset": False,
                        **({"provider_start_guard_enabled":True,"provider_error_preflight_required":True} if provider_start_guard else {}),
                        "daily_starts_enforced": not disable_daily_starts,
                        "request_window_seconds": 1200 if request_window else 600,
                        "cloud_http_timeout_seconds": commerce_timeout(request_window),
                        "legacy_commerce_traffic_unchanged": True,
                        **({'native_output_policy_enabled':True,'public_native_preflight_required':True} if native_output_context else {}),
                        **({'output_recovery_enabled':True,'public_recovery_preflight_required':True,'per_request_token_limit_removed':False} if output_recovery else {}),
                        **(
                            {
                                "watchdog_traffic_unchanged": True,
                                "production_vps_unchanged": True,
                                "diagnostic_endpoint": commerce["url"]
                                + "/kanus-go/v1/resources/status",
                            }
                            if diagnostics_only
                            else {}
                        ),
                        "next_step": (
                            "Owner-authenticated GET counters only; do not install this diagnostic tag on VPS. Model routes are disabled."
                            if diagnostics_only
                            else "Owner-authenticated completed-output recovery preflight must pass before changing VPS routes; provider token limit is not removed." if output_recovery else "Owner-authenticated native preflight must pass before changing VPS routes; large-output proof is still required." if native_output_context else "Run the reviewed VPS installer using this managed_origin; first authorized model request owns any start."
                        ),
                    },
                    indent=2,
                ),
                flush=True,
            )
        except Exception:
            if (
                watchdog_changed
                and new_watchdog
                and active_revision(service("us-watchdog")) == new_watchdog
            ):
                gcloud(
                    [
                        "run",
                        "services",
                        "update-traffic",
                        "us-watchdog",
                        "--region=" + REGION,
                        "--to-revisions=" + old["us-watchdog"] + "=100",
                    ]
                )
                print(
                    "Watchdog traffic restored to the previous revision. No model request or VM start was sent.",
                    flush=True,
                )
            raise


if __name__ == "__main__":
    try:
        if sys.argv[1:] not in (
            [],
            ["--diagnostics-only"],
            ["--disable-daily-runtime"],
            ["--runtime-60-10"],
            ["--native-output-context"],
            ["--output-recovery"],
            ["--long-project-window"],
            ["--no-daily-start-limit"],
            ["--provider-start-guard"],
        ):
            raise Blocked("unsupported_arguments")
        main(
            diagnostics_only=sys.argv[1:] == ["--diagnostics-only"],
            disable_daily_runtime=sys.argv[1:] == ["--disable-daily-runtime"],
            runtime_profile=sys.argv[1:]==["--runtime-60-10"],
            native_output_context=sys.argv[1:]==['--native-output-context'],
            output_recovery=sys.argv[1:]==['--output-recovery'],
            request_window=sys.argv[1:]==['--long-project-window'],
            disable_daily_starts=sys.argv[1:]==['--no-daily-start-limit'],
            provider_start_guard=sys.argv[1:]==['--provider-start-guard'],
        )
    except Blocked as error:
        print("PIPELINE_BLOCKED: " + str(error), file=sys.stderr)
        sys.exit(1)
    except Exception:
        print(
            "PIPELINE_BLOCKED: setup_or_provider_error; private details suppressed",
            file=sys.stderr,
        )
        sys.exit(1)
