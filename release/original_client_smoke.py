"""Check the original .12 binary and unauthenticated boundary; no model call."""
import argparse
import hashlib
import io
import json
import os
import pathlib
import platform
import signal
import socket
import subprocess
import tarfile
import tempfile
import time
import urllib.error
import urllib.request

from publish_candidate import DISTRIBUTIONS, verify_distribution

BASE = "http://127.0.0.1:4477"
BINARY_SHA256 = "7107b16a32c76b4fb4bff959ea9bb57dd20b4285684752f00d533eb28fded332"


def read_json(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as response:
        return json.load(response)


def check_original_client():
    version = read_json("/api/version")
    if version.get("version") != "2026.11.06.12" or version.get("revision") != "attachments-connections":
        raise RuntimeError("original_revision_not_verified")
    with urllib.request.urlopen(BASE + "/", timeout=5) as response:
        html = response.read(2 << 20).decode("utf-8")
    for element in ["fileinput", "attachmentchips", "connectionselect", "connectionedit", "connectionprobe", "licenseform"]:
        if 'id="' + element + '"' not in html:
            raise RuntimeError("original_ui_control_missing:" + element)
    if "files.length>12" not in html or "262144" not in html or "1048576" not in html:
        raise RuntimeError("original_attachment_declaration_changed")
    # Exactly one local mutation: an unlicensed attachment must be rejected.
    # This is not a positive test of attachments with a valid license.
    boundary = "KANUS_ORIGINAL_12_BOUNDARY"
    body = ("--" + boundary + '\r\nContent-Disposition: form-data; name="files"; filename="fixture.txt"\r\n'
            + "Content-Type: text/plain\r\n\r\nLocal fixture.\r\n--" + boundary + "--\r\n").encode()
    req = urllib.request.Request(BASE + "/api/attachments", body,
          {"Origin": BASE, "Content-Type": "multipart/form-data; boundary=" + boundary}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code
    if status != 409:
        raise RuntimeError("unlicensed_attachment_boundary_changed:" + str(status))
    state = read_json("/api/state")
    if state.get("uploads"):
        raise RuntimeError("unlicensed_attachment_was_saved")
    return {"original_version": version, "original_linux_client_sanity": "PASS",
            "original_ui_controls": "PASS", "unlicensed_attachment_rejected": "PASS",
            "original_attachment_limits": {"source": "Official archive readme and embedded UI", "files": 12,
                                           "per_file_bytes": 262144, "total_bytes": 1048576},
            "licensed_attachment_and_mcp_operations": "NOT TESTED",
            "native_windows_gui": "NOT TESTED", "real_model": "NOT TESTED",
            "production_credential_provided": False, "model_request_sent_by_test": False,
            "paid_customer_acceptance": "NOT TESTED", "commercial_ready": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=pathlib.Path)
    args = parser.parse_args()
    if platform.system() != "Linux" or platform.machine() not in ["x86_64", "amd64"]:
        raise RuntimeError("linux_amd64_required")
    if args.archive.is_symlink() or args.archive.stat().st_size > 24 << 20:
        raise RuntimeError("archive_bounds")
    data = args.archive.read_bytes()
    verify_distribution(data, DISTRIBUTIONS[1])
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        members = [m for m in archive.getmembers() if m.isfile() and pathlib.PurePosixPath(m.name).name == "US"]
        if len(members) != 1:
            raise RuntimeError("original_executable_missing")
        executable = archive.extractfile(members[0]).read()
    if hashlib.sha256(executable).hexdigest() != BINARY_SHA256:
        raise RuntimeError("original_executable_identity_mismatch")
    with socket.socket() as port:
        port.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        port.bind(("127.0.0.1", 4477))
    parent = pathlib.Path(os.environ.get("RUNNER_TEMP", str(pathlib.Path.cwd())))
    with tempfile.TemporaryDirectory(prefix="kanus-original-12-", dir=parent) as folder:
        root = pathlib.Path(folder)
        binary = root / "US"
        binary.write_bytes(executable)
        binary.chmod(0o700)
        workspace = root / "project"
        workspace.mkdir()
        home = root / "home"
        home.mkdir()
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(home),
               "XDG_CONFIG_HOME": str(home / "config"), "BROWSER": "/bin/true",
               "US_DESK": str(workspace / ".us-desk.json"), "US_DESK_BASE": "",
               "US_DOOR_PROBE": "0", "US_REAL_MODEL_TEST": "0",
               "US_REAL_MODEL_E2E": "0", "US_REA_NETWORK_TEST": "0"}
        for name in ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
                     "http_proxy", "https_proxy", "all_proxy", "no_proxy"]:
            if name in os.environ:
                env[name] = os.environ[name]
        with (root / "startup.log").open("wb") as log:
            process = subprocess.Popen([str(binary), "--gui", "--root", str(workspace)],
                                       cwd=workspace, env=env, stdout=log, stderr=log, start_new_session=True)
            try:
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("original_process_exited")
                    try:
                        read_json("/api/version")
                        break
                    except urllib.error.URLError:
                        pass
                    time.sleep(.1)
                else:
                    raise RuntimeError("original_process_startup_timeout")
                print(json.dumps(check_original_client(), ensure_ascii=False))
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGINT)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGTERM)
                        process.wait(timeout=5)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        if isinstance(error, RuntimeError):
            raise SystemExit("ORIGINAL_CLIENT_BLOCKED: " + str(error))
        raise SystemExit("ORIGINAL_CLIENT_BLOCKED: " + type(error).__name__ + "; private details suppressed")
