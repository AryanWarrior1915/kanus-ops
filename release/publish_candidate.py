"""Package pinned distributions and publish a verified GitHub prerelease only."""
import argparse
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass

REPOSITORY = "AryanWarrior1915/kanus-ops"
WORKFLOW = "pipeline-regression.yml"
PRODUCT_VERSION = "2026.11.06.12"
PINNED_DISTRIBUTION_MIRROR_TAG = "candidate-20261216-34e01a57ae46"
MAX_DISTRIBUTION_BYTES = 24 * 1024 * 1024


class ReleaseError(Exception):
    pass


@dataclass(frozen=True)
class Distribution:
    name: str
    sha256: str
    binary_sha256: str
    kind: str


DISTRIBUTIONS = (
    Distribution(
        "US-panel-2026.11.06.12-attachments-windows-amd64-7a826392097b.zip",
        "aaa83fc46dbdec52e58a7ffc1214a5b268cd1996411dab5f71437205b938e9c0",
        "7a826392097bb2de86819c081a8b2610467780efb1e61540592afb5816bc9917",
        "windows",
    ),
    Distribution(
        "US-panel-2026.11.06.12-attachments-linux-amd64-7107b16a32c7.tar.gz",
        "71d30935fe7a2e6ee5ca7d846cd4d1e4bf9bcebcd4a45c128e521c55a6e603e6",
        "7107b16a32c76b4fb4bff959ea9bb57dd20b4285684752f00d533eb28fded332",
        "linux",
    ),
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_distribution(data, distribution):
    if digest(data) != distribution.sha256:
        raise ReleaseError("distribution_checksum_mismatch")
    if distribution.kind == "windows":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            files = [(m.filename, m.file_size, lambda m=m: archive.read(m))
                     for m in members if not m.is_dir()]
            verify_members(files, distribution.binary_sha256)
    else:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
            members = archive.getmembers()
            if any(not (m.isfile() or m.isdir()) for m in members):
                raise ReleaseError("unexpected_archive_member")
            files = [(m.name, m.size, lambda m=m: archive.extractfile(m).read())
                     for m in members if m.isfile()]
            verify_members(files, distribution.binary_sha256)


def verify_members(files, binary_sha256):
    if not 1 <= len(files) <= 256:
        raise ReleaseError("archive_member_count")
    matched = 0
    names = set()
    for name, size, read in files:
        path = pathlib.PurePosixPath(name)
        if (path.is_absolute() or ".." in path.parts or "\\" in name
                or pathlib.PureWindowsPath(name).is_absolute() or name in names):
            raise ReleaseError("unsafe_archive_path")
        names.add(name)
        if not 0 <= size <= 32 * 1024 * 1024:
            raise ReleaseError("archive_member_size")
        matched += digest(read()) == binary_sha256
    if matched != 1:
        raise ReleaseError("embedded_binary_identity_mismatch")


def download_distribution(distribution, prefer_mirror=False):
    """Read one pinned public archive; only transport failures permit a mirror."""
    if distribution not in DISTRIBUTIONS:
        raise ReleaseError("distribution_not_pinned")
    sources = (
        ("primary", "https://kanus.org/downloads/" + distribution.name),
        ("mirror", "https://github.com/" + REPOSITORY + "/releases/download/"
         + PINNED_DISTRIBUTION_MIRROR_TAG + "/" + distribution.name),
    )
    if prefer_mirror:
        sources = tuple(reversed(sources))
    for position, (source, url) in enumerate(sources):
        print(json.dumps({"distribution_download_source": source, "phase": "fetch"}), flush=True)
        request = urllib.request.Request(url, headers={"User-Agent": "KANUS-release-packager"})
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                data = response.read(MAX_DISTRIBUTION_BYTES + 1)
        except urllib.error.HTTPError as error:
            # HTTP rejection is not a transport failure, including auth/rate limits.
            raise ReleaseError("distribution_" + source + "_http_" + str(error.code)) from None
        except (urllib.error.URLError, TimeoutError):
            if position == 0:
                print(json.dumps({"distribution_download_source": source,
                                  "phase": "network_error_using_other_pinned_source"}), flush=True)
                continue
            raise ReleaseError("distribution_" + source + "_network_error") from None
        if len(data) > MAX_DISTRIBUTION_BYTES:
            raise ReleaseError("distribution_download_size")
        # Verification errors never select another source. Both archive and
        # embedded binary identities must match the existing distribution pins.
        verify_distribution(data, distribution)
        return data
    raise ReleaseError("distribution_download_unavailable")


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root)


def verify_checkout(root, source_sha):
    if not re.fullmatch(r"[a-f0-9]{40}", source_sha):
        raise ReleaseError("invalid_source_sha")
    if git(root, "rev-parse", "HEAD").decode().strip() != source_sha:
        raise ReleaseError("checkout_identity_mismatch")
    if git(root, "status", "--porcelain", "--untracked-files=all"):
        raise ReleaseError("checkout_not_clean")
    path = root / "chatgpt-satis-hazir/pipeline/verify_recovered_sources.py"
    spec = importlib.util.spec_from_file_location("release_source_identity", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.verify(path.parent)


def build_source_panel(root, output, source_sha):
    """Build the new client from this commit; never relabel a legacy binary."""
    module = root / "panel"
    binaries = {}
    build_env = dict(os.environ)
    build_env.pop("GITHUB_TOKEN", None)
    build_env.pop("GH_TOKEN", None)
    for system, filename in (("windows", "KANUS-source-panel-windows-amd64.exe"),
                             ("linux", "KANUS-source-panel-linux-amd64")):
        env = dict(build_env, GOOS=system, GOARCH="amd64", CGO_ENABLED="0")
        flags = "-X main.sourceRevision=" + source_sha
        if system == "windows":
            flags += " -H=windowsgui"
        path = output / filename
        subprocess.run(["go", "build", "-mod=readonly", "-trimpath", "-ldflags", flags,
                        "-o", str(path), "."], cwd=module, env=env, check=True)
        binaries[filename] = path.read_bytes()
    raw = subprocess.check_output(["go", "list", "-m", "-json", "all"], cwd=module, env=build_env).decode()
    decoder = json.JSONDecoder()
    modules = []
    while raw.strip():
        item, index = decoder.raw_decode(raw.lstrip())
        modules.append(item)
        raw = raw.lstrip()[index:]
    notices = {}
    for item in modules:
        if not item.get("Version"):
            continue
        base = pathlib.Path(item["Dir"])
        licenses = sorted(base.rglob("LICENSE*"))
        if not licenses:
            raise ReleaseError("dependency_license_missing")
        for path in licenses:
            if path.is_file():
                name = "LICENSES/" + item["Path"].replace("/", "_") + "/" + path.relative_to(base).as_posix()
                notices[name] = path.read_bytes()
    goroot = pathlib.Path(subprocess.check_output(["go", "env", "GOROOT"], cwd=module, env=build_env).decode().strip())
    notices["LICENSES/Go_LICENSE"] = (goroot / "LICENSE").read_bytes()
    package = output / ("KANUS-source-panel-" + source_sha[:12] + ".zip")
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, body in {**binaries, **notices, "OKU_TR.txt": (module / "README_TR.md").read_bytes()}.items():
            info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if name in binaries else 0o644) << 16
            archive.writestr(info, body)
    return package, {"revision": "commercial-source-rebuild", "source_commit": source_sha,
                     "source_available": True, "native_windows_gui": "NOT TESTED",
                     "live_model": "NOT TESTED", "archive": package.name,
                     "binaries": [{"name": name, "sha256": digest(body)} for name, body in binaries.items()]}


def build_original_site_archive(root, output, source_sha):
    spec = importlib.util.spec_from_file_location("kanus_original_site_builder", root / "release/build_original_site.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    snapshot = builder.load_snapshot(root / "website/original-12-snapshot")
    path = output / ("KANUS-original-12-site-" + source_sha[:12] + ".zip")
    with tempfile.TemporaryDirectory(prefix=".site-package-", dir=output) as directory:
        stage = pathlib.Path(directory) / "bundle"
        details = builder.prepare(stage, snapshot)
        if (details["commercial_ready"] is not False or details["desktop_binaries_changed"] is not False
                or details["server_deployment_sent"] is not False or details["experimental_panel_included"] is not False):
            raise ReleaseError("original_site_scope_changed")
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for source in sorted(stage.rglob("*")):
                if not source.is_file():
                    continue
                if source.is_symlink():
                    raise ReleaseError("original_site_symlink")
                info = zipfile.ZipInfo(source.relative_to(stage).as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
                info.external_attr = 0o100644 << 16
                archive.writestr(info, source.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return path, {"archive": path.name, "sha256": digest(path.read_bytes()),
                  "original_product_version": "2026.11.06.12", "desktop_binaries_changed": False,
                  "new_asset": details["new_asset"], "new_asset_sha256": details["new_asset_sha256"],
                  "new_index_sha256": details["new_index_sha256"],
                  "commercial_copy_changes": len(details["commercial_copy_changes"]),
                  "source_pins": details["source_pins"], "server_deployment_sent": False}


def prepare(root, output, source_sha, ci=None, include_panel=False, include_original_site=False, prefer_mirror=False):
    snapshot = verify_checkout(root, source_sha)
    output.mkdir(parents=True, exist_ok=True)
    assets = []
    for distribution in DISTRIBUTIONS:
        path = output / distribution.name
        if path.exists():
            data = path.read_bytes()
        else:
            data = download_distribution(distribution, prefer_mirror=prefer_mirror)
        if len(data) > MAX_DISTRIBUTION_BYTES:
            raise ReleaseError("distribution_download_size")
        verify_distribution(data, distribution)
        path.write_bytes(data)
        assets.append(path)
    source = output / ("kanus-ops-source-" + source_sha[:12] + ".zip")
    source.write_bytes(git(root, "archive", "--format=zip", "--prefix=kanus-ops-source/", source_sha))
    assets.append(source)
    rebuilt = None
    if include_panel:
        package, rebuilt = build_source_panel(root, output, source_sha)
        assets.append(package)
    original_site = None
    if include_original_site:
        package, original_site = build_original_site_archive(root, output, source_sha)
        assets.append(package)
    date = git(root, "show", "-s", "--format=%cs", source_sha).decode().strip()
    tag = "candidate-" + date.replace("-", "") + "-" + source_sha[:12]
    manifest = {
        "schema_version": 1, "channel": "prerelease", "product_version": PRODUCT_VERSION,
        "release_tag": tag, "source_commit": source_sha,
        "cloud_source_sha256": snapshot["cloud_source_sha256"],
        "desktop_binaries_rebuilt": bool(rebuilt), "original_distributions_rebuilt": False, "commercial_ready": False,
        "source_panel": rebuilt,
        "original_site_update": original_site,
        "full_published_windows_source_recovered": False,
        "acceptance": {"windows": "USER_MANUAL_REPORT_ONLY", "live_model_and_project": "HISTORICAL_PASS",
                       "payment_webhook_smtp": "NOT_VERIFIED", "live_image_gpu": "NOT_TESTED"},
        "runtime_policy": {"daily_runtime_enforced": False, "daily_starts_enforced": False,
                           "max_uptime_seconds": 3600, "idle_seconds": 600,
                           "request_window_seconds": 1200, "cloud_http_timeout_seconds": 1800},
        "ci": ci or {"conclusion": "NOT_VERIFIED"},
        "assets": [{"name": p.name, "bytes": p.stat().st_size, "sha256": digest(p.read_bytes())} for p in assets],
        "live_deployment_sent": False,
    }
    path = output / "RELEASE_MANIFEST.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    assets.append(path)
    sums = output / "SHA256SUMS.txt"
    sums.write_text("".join(digest(p.read_bytes()) + "  " + p.name + "\n" for p in assets))
    assets.append(sums)
    return manifest, assets


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class GitHub:
    def __init__(self, token):
        self.token = token
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, method, path, value=None, data=None, upload=False):
        host = "uploads.github.com" if upload else "api.github.com"
        url = "https://" + host + "/repos/" + REPOSITORY + path
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                   "X-GitHub-Api-Version": "2022-11-28"}
        if value is not None:
            data = json.dumps(value).encode()
        if data is not None:
            headers["Content-Type"] = "application/octet-stream" if upload else "application/json"
        req = urllib.request.Request(url, data, headers, method=method)
        try:
            with self.opener.open(req, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 404 and method == "GET" and path.startswith(("/releases/tags/", "/git/ref/tags/")):
                return None
            raise ReleaseError("github_http_" + str(error.code)) from None


def verified_ci(api, source_sha):
    ref = api.request("GET", "/git/ref/heads/main")
    if ref["object"]["sha"] != source_sha:
        raise ReleaseError("source_is_not_current_main")
    path = "/actions/workflows/" + WORKFLOW + "/runs?" + urllib.parse.urlencode(
        {"head_sha": source_sha, "event": "push", "status": "completed", "per_page": 100})
    runs = api.request("GET", path)["workflow_runs"]
    passed = [r for r in runs if r["head_sha"] == source_sha and r["head_branch"] == "main"
              and r["event"] == "push" and r["conclusion"] == "success"
              and r["head_repository"]["full_name"] == REPOSITORY]
    if not passed:
        raise ReleaseError("matching_main_ci_not_passed")
    run = min(passed, key=lambda r: r["id"])
    return {"conclusion": "success", "run_id": run["id"], "head_sha": source_sha,
            "url": "https://github.com/" + REPOSITORY + "/actions/runs/" + str(run["id"])}


def asset_matches(remote, path):
    return (remote.get("name") == path.name and remote.get("size") == path.stat().st_size
            and remote.get("digest") == "sha256:" + digest(path.read_bytes()))


def publish(api, manifest, assets):
    if manifest["channel"] != "prerelease" or manifest["commercial_ready"] is not False:
        raise ReleaseError("stable_release_not_authorized_by_evidence")
    source_sha = manifest["source_commit"]
    ci = verified_ci(api, source_sha)
    if ci != manifest["ci"]:
        raise ReleaseError("ci_evidence_changed")
    tag = manifest["release_tag"]
    existing = api.request("GET", "/releases/tags/" + tag)
    body = ("Sürüm adayı; satışa hazır son sürüm onayı değildir.\n\n"
            "US-panel arşivleri mevcut 2026.11.06.12 derlemeleridir; bu özgün dosyalar yeniden derlenmedi. "
            "Tam Windows Go kaynakları eksik; ödeme/webhook/SMTP ve gerçek görsel GPU kabulü açık.\n\n"
            "Kaynak commit: `" + source_sha + "`. [CI](" + ci["url"] + "). "
            "SHA256SUMS.txt ve RELEASE_MANIFEST.json dosyaları kapsamı ve kimlikleri kaydeder. "
            "Üretim servisi, GPU veya mağaza ayarı değiştirilmedi.")
    if manifest.get("source_panel"):
        body += ("\n\n**Yeni kaynak paneli:** `" + manifest["source_panel"]["archive"]
                 + "`. Bu ZIP'teki Windows/Linux istemcileri bu commit'ten yeni derlendi. "
                 "Lisans kaydı, metin ekleri, dosya inceleme/uygulama ve HTTP MCP/uygulama profilleri içerir. "
                 "Windows native birim testleri ve tarayıcı fixture'ları CI kapsamındadır; "
                 "yeni Windows GUI ve gerçek model/ödeme kabulü henüz doğrulanmadı.")
    if manifest.get("original_site_update"):
        body += ("\n\n**Özgün .12 sitesi için düzeltme paketi:** `"
                 + manifest["original_site_update"]["archive"]
                 + "`. Mevcut arayüz ve özgün .12 indirmeleri korunur; dört dilde yalnız 12 ticari metin düzeltilir. "
                 "Yeni JS önce, kök HTML sonra yüklenir; geri dönüş dosyaları pakettedir. "
                 "Hostinger canlı site yüklemesi yapılmadı; masaüstü ikilileri değiştirilmedi.")
    if existing and (existing.get("target_commitish") != source_sha or existing.get("prerelease") is not True):
        raise ReleaseError("existing_release_identity_mismatch")
    tag_ref = api.request("GET", "/git/ref/tags/" + tag)
    if tag_ref is None:
        tag_ref = api.request("POST", "/git/refs", {"ref": "refs/tags/" + tag, "sha": source_sha})
    if tag_ref["object"]["sha"] != source_sha:
        raise ReleaseError("release_tag_identity_mismatch")
    release = existing or api.request("POST", "/releases", {
        "tag_name": tag, "target_commitish": source_sha, "name": "KAN.US " + PRODUCT_VERSION + " — aday " + source_sha[:12],
        "body": body, "draft": True, "prerelease": True, "make_latest": "false"})
    if release.get("target_commitish") != source_sha or release.get("prerelease") is not True:
        raise ReleaseError("existing_release_identity_mismatch")
    remote_assets = {a["name"]: a for a in release.get("assets", [])}
    if set(remote_assets) - {p.name for p in assets}:
        raise ReleaseError("unexpected_release_asset")
    for path in assets:
        remote = remote_assets.get(path.name)
        if remote is None:
            if release.get("draft") is not True:
                raise ReleaseError("published_release_is_incomplete")
            remote = api.request("POST", "/releases/" + str(release["id"]) + "/assets?name="
                                 + urllib.parse.quote(path.name, safe=""), data=path.read_bytes(), upload=True)
        if not asset_matches(remote, path):
            raise ReleaseError("uploaded_asset_identity_mismatch")
    if release.get("draft"):
        release = api.request("PATCH", "/releases/" + str(release["id"]),
                              {"draft": False, "prerelease": True, "make_latest": "false"})
    if release.get("draft") is not False or release.get("prerelease") is not True:
        raise ReleaseError("publication_not_verified")
    return {"release_url": "https://github.com/" + REPOSITORY + "/releases/tag/" + tag,
            "channel": "prerelease", "commercial_ready": False, "assets_verified": len(assets)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--output", type=pathlib.Path)
    parser.add_argument("--include-panel", action="store_true")
    parser.add_argument("--include-original-site", action="store_true")
    parser.add_argument("--prefer-pinned-mirror", action="store_true")
    args = parser.parse_args()
    root = pathlib.Path(__file__).resolve().parents[1]
    sha = os.environ.get("SOURCE_SHA") or git(root, "rev-parse", "HEAD").decode().strip()
    api, ci = None, None
    if args.publish:
        if os.environ.get("GITHUB_REPOSITORY") != REPOSITORY or not os.environ.get("GITHUB_TOKEN"):
            raise ReleaseError("github_release_identity_missing")
        api = GitHub(os.environ["GITHUB_TOKEN"])
        ci = verified_ci(api, sha)
    manifest, assets = prepare(root, args.output or root / "release-output", sha, ci,
                              args.include_panel, args.include_original_site, args.prefer_pinned_mirror)
    print(json.dumps(publish(api, manifest, assets) if api else {
        "prepared": True, "published": False, "channel": "prerelease", "commercial_ready": False,
        "assets": [p.name for p in assets]}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except ReleaseError as error:
        raise SystemExit("RELEASE_BLOCKED: " + str(error))
    except Exception as error:
        raise SystemExit("RELEASE_BLOCKED: " + type(error).__name__ + "; private details suppressed")
