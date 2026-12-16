"""Published Linux panel -> production model -> new project; never a Windows GUI test.
Only a structurally restricted generated add(a,b) function is executed.
"""

import ast, hashlib, io, json, os, pathlib, pwd, socket, subprocess, sys, tarfile, time, urllib.request
from vps_install import Guard, OPENER, get, owner_credential

AUTHORITY = "https://api.kanus.org"
PANEL = "http://127.0.0.1:4477"
MODEL = "deepseek-v4.1-flash"
PANEL_REVISION = "project-protocol"
PACKAGE = (
    "https://kanus.org/downloads/US-panel-2026.11.06.12-linux-amd64-207b1248.tar.gz"
)
PACKAGE_SHA = "e2e9f984776a4b373fa0aaab832347680dd5ac5dbae8101387732d212af24a4f"
ELF_SHA = "207b1248ed2c485ccd49efccce7d59c0f9f0fe8caf71ef8895dbee5407375889"
PROMPT = "Yeni küçük bir Python proje oluştur. Yalnız calculator.py ve README.md dosyalarını create_file ile öner. calculator.py yalnız def add(a, b): return a + b fonksiyonunu içersin; import, dekoratör, açıklama dizgesi ve üst düzey çağrı kullanma. README.md içinde KANUS_GPU_PROJECT_OK yazsın. Başka dosya oluşturma. Test yapılmış gibi yazma. Sistemindeki version:1 JSON işlem şemasına uy."


def check_generated_function(source):
    if len(source) > 8192:
        raise Guard("generated_source_bounds")
    try:
        tree = ast.parse(source)
        expected = ast.parse("def add(a, b):\n    return a + b\n")
    except (SyntaxError, ValueError):
        raise Guard("generated_source_invalid") from None
    if ast.dump(tree, include_attributes=False) != ast.dump(
        expected, include_attributes=False
    ):
        raise Guard("generated_source_outside_exact_safe_ast")
    namespace = {"__builtins__": {}}
    exec(compile(tree, "<restricted-generated-calculator>", "exec"), namespace)
    cases = [(0, 0, 0), (2, 3, 5), (-7, 3, -4), (2**63, 1, 2**63 + 1)]
    for a, b, wanted in cases:
        if namespace["add"](a, b) != wanted:
            raise Guard("generated_function_test_failed")
    return len(cases)


def verify_project(workspace, credential):
    calculator = workspace / "calculator.py"
    readme = workspace / "README.md"
    files = {}
    for path in workspace.rglob("*"):
        if path.is_symlink():
            raise Guard("project_symlink_rejected")
        if path.is_file():
            if path.stat().st_size > 1 << 20:
                raise Guard("project_file_bounds")
            body = path.read_bytes()
            if credential.encode() in body:
                raise Guard("credential_persistence_detected_value_suppressed")
            if not path.relative_to(workspace).parts[0].startswith(".us-"):
                if (
                    path.name not in ("calculator.py", "README.md")
                    or path.parent != workspace
                ):
                    raise Guard("unexpected_generated_file")
                files[path.name] = hashlib.sha256(body).hexdigest()
    if (
        set(files) != {"calculator.py", "README.md"}
        or "KANUS_GPU_PROJECT_OK" not in readme.read_text()
    ):
        raise Guard("project_files_not_verified")
    rows = list((workspace / ".us-tasks").glob("*.json"))
    if len(rows) != 1 or json.loads(rows[0].read_bytes()).get("Status") != "completed":
        raise Guard("panel_task_not_completed")
    return {
        "files_sha256": files,
        "semantic_test_cases": check_generated_function(calculator.read_text()),
    }


def failure_summary(workspace):
    codes = {
        "unknown field": "unknown_field",
        "cannot unmarshal": "field_type_mismatch",
        "Model akışı tamamlanmadı": "stream_incomplete",
        "token_limit": "token_limit",
        "Model dosya önerisi üretmedi": "no_file_proposal",
        "Okuma turu sınırına": "read_round_limit",
        "gizli": "sensitive_content_guard",
        "işlem sürümü": "version_or_count",
        "JSON": "action_json",
    }
    tasks = []
    for path in (workspace / ".us-tasks").glob("*.json"):
        if path.is_symlink() or path.stat().st_size > 16384:
            continue
        row = json.loads(path.read_bytes())
        status = row.get("Status")
        note = str(row.get("Note", ""))
        tasks.append(
            {
                "status": (
                    status
                    if status in ("running", "failed", "completed", "awaiting_review")
                    else "unknown"
                ),
                "reason_codes": [code for text, code in codes.items() if text in note],
            }
        )
    return {
        "panel_project": "NOT_VERIFIED",
        "expected_files_present": {
            name: (workspace / name).is_file() and not (workspace / name).is_symlink()
            for name in ("calculator.py", "README.md")
        },
        "tasks": tasks,
        "raw_content": "suppressed",
    }


def act(value):
    request = urllib.request.Request(
        PANEL + "/api/act",
        data=json.dumps(value).encode(),
        headers={"Content-Type": "application/json", "Origin": PANEL},
    )
    with OPENER.open(request, timeout=15) as response:
        if response.status != 200:
            raise Guard("panel_action_not_accepted")
        body = response.read((1 << 20) + 1)
    if len(body) > 1 << 20:
        raise Guard("panel_state_bounds")
    return json.loads(body)


def download_panel(destination):
    with OPENER.open(PACKAGE, timeout=60) as response:
        body = response.read((8 << 20) + 1)
    if hashlib.sha256(body).hexdigest() != PACKAGE_SHA:
        raise Guard("published_panel_package_hash_mismatch")
    with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as archive:
        member = archive.getmember("KANUS-linux-amd64/US")
        if not member.isfile() or member.size > 16 << 20:
            raise Guard("published_panel_member_invalid")
        binary = archive.extractfile(member).read((16 << 20) + 1)
    if hashlib.sha256(binary).hexdigest() != ELF_SHA or not binary.startswith(
        b"\x7fELF"
    ):
        raise Guard("published_panel_binary_hash_mismatch")
    destination.write_bytes(binary)
    destination.chmod(0o755)


def run():
    if os.geteuid() != 0 or not sys.stdout.isatty() or os.uname().machine != "x86_64":
        raise Guard("interactive_linux_amd64_root_required")
    status, headers, body = get(AUTHORITY + "/healthz")
    if (
        status != 200
        or headers.get("X-KANUS-Model-Pipeline") != "v1"
        or body.strip() != b"ok"
    ):
        raise Guard("live_pipeline_not_connected")
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", 4477))
    account = pwd.getpwnam("uslic")
    base = pathlib.Path("/var/lib/kanus-panel-project-tests")
    if base.is_symlink():
        raise Guard("project_test_parent_symlink")
    if not base.exists():
        base.mkdir(mode=0o750)
        os.chown(base, 0, account.pw_gid)
    st = base.stat()
    if st.st_uid != 0 or st.st_gid != account.pw_gid or st.st_mode & 0o027:
        raise Guard("project_test_parent_permissions")
    import datetime, uuid

    folder = base / (
        datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=3))).strftime(
            "%Y%m%dT%H%M%S%z"
        )
        + "-"
        + uuid.uuid4().hex[:8]
    )
    folder.mkdir(mode=0o750)
    os.chown(folder, 0, account.pw_gid)
    workspace = folder / "project"
    workspace.mkdir(mode=0o700)
    os.chown(workspace, account.pw_uid, account.pw_gid)
    binary = folder / "US"
    download_panel(binary)
    credential = owner_credential()
    status, _, body = get(AUTHORITY + "/v1/credits/status", credential)
    policy = json.loads(body)
    if (
        status != 200
        or policy.get("valid") is not True
        or policy.get("unlimited") is not True
    ):
        raise Guard("owner_authority_rejected")
    environment = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "BROWSER": "/bin/true",
        "US_DESK": str(workspace / ".us-desk.json"),
        "US_DESK_BASE": "",
        "US_DOOR_PROBE": "0",
        "US_REAL_MODEL_TEST": "0",
    }
    process = subprocess.Popen(
        [str(binary), "--gui", "--root", str(workspace)],
        cwd=workspace,
        env=environment,
        user=account.pw_uid,
        group=account.pw_gid,
        extra_groups=[],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for attempt in range(100):
            if process.poll() is not None:
                raise Guard("published_panel_process_exited")
            try:
                status, _, body = get(PANEL + "/api/version", timeout=1)
                version = json.loads(body)
                if (
                    status == 200
                    and version.get("version") == "2026.11.06.12"
                    and version.get("revision") == PANEL_REVISION
                ):
                    break
            except Exception:
                pass
            time.sleep(0.1)
        else:
            raise Guard("published_panel_readiness_timeout")
        state = act({"op": "license", "text": credential})
        if state.get(
            "licenseStatus"
        ) != "verified" or "Sınırsız kredi" not in state.get("licenseNote", ""):
            raise Guard("panel_license_not_verified")
        act({"op": "task", "text": PROMPT})
        started = time.monotonic()
        note_at = started
        print(
            "PANEL_PROJECT_TEST_RUNNING: published Linux panel; actual production model request; no native Windows proof",
            flush=True,
        )
        while time.monotonic() - started < 1220:
            if process.poll() is not None:
                raise Guard("panel_process_exited_during_task")
            status, _, body = get(PANEL + "/api/state", limit=1 << 20, timeout=10)
            state = json.loads(body)
            if status != 200:
                raise Guard("panel_poll_failed")
            if state.get("calling") is False:
                try:
                    proof = verify_project(workspace, credential)
                except Guard:
                    print(json.dumps(failure_summary(workspace), indent=2), flush=True)
                    raise
                proof.update(
                    {
                        "panel_project_creation": "PASS",
                        "scope": "Published Linux panel HTTP actions -> production model -> applied project and 4 restricted semantic tests",
                        "native_windows": "NOT TESTED",
                        "browser_gui": "NOT TESTED",
                        "gpu_provider_identity": "PENDING_CLOUD_READ_ONLY_CORROBORATION",
                        "project_directory": str(workspace),
                        "panel_revision": PANEL_REVISION,
                        "panel_output_policy": state.get('outputPolicy') if state.get('outputPolicy') in ('model_default','legacy_8192') else 'unknown',
                        "token_limit_removed": "NOT VERIFIED",
                    }
                )
                (folder / "proof.json").write_text(json.dumps(proof, indent=2))
                print(json.dumps(proof, indent=2), flush=True)
                return
            if time.monotonic() - note_at >= 15:
                print(
                    "PANEL_PROJECT_TEST_PENDING: no successful project proof yet",
                    flush=True,
                )
                note_at = time.monotonic()
            time.sleep(1)
        raise Guard("panel_project_test_deadline")
    finally:
        try:
            act({"op": "model-stop"})
        except Exception:
            pass
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        credential = ""


if __name__ == "__main__":
    try:
        run()
    except Guard as error:
        print("PANEL_PROJECT_BLOCKED: " + str(error), file=sys.stderr)
        sys.exit(1)
    except Exception:
        print(
            "PANEL_PROJECT_BLOCKED: test_or_connection_error; private details suppressed",
            file=sys.stderr,
        )
        sys.exit(1)
