"""Prepare an additive kanus.org download directory; never deploy a server."""
import argparse
import hashlib
import html
import io
import json
import os
import pathlib
import shutil
import stat
import tempfile
import urllib.request
import zipfile

SOURCE_COMMIT = "0b9c2f39fe5ea0d8ad694f20e5800de463d58574"
REPOSITORY = "https://github.com/AryanWarrior1915/kanus-ops"
RELEASE_TAG = "candidate-20261216-" + SOURCE_COMMIT[:12]
RELEASE_URL = REPOSITORY + "/releases/tag/" + RELEASE_TAG
ARCHIVE_NAME = "KANUS-source-panel-" + SOURCE_COMMIT[:12] + ".zip"
ARCHIVE_URL = REPOSITORY + "/releases/download/" + RELEASE_TAG + "/" + ARCHIVE_NAME
ARCHIVE_SHA256 = "874363ab74e652e4d42a9218c006d52e87f28d4ad4061a4139b18da9d85d7bc7"
ARCHIVE_BYTES = 12666534
MAX_ARCHIVE_BYTES = 24 << 20
EXPECTED_MEMBERS = {
    "KANUS-source-panel-windows-amd64.exe",
    "KANUS-source-panel-linux-amd64",
    "LICENSES/github.com_jchv_go-webview2/LICENSE",
    "LICENSES/github.com_jchv_go-webview2/webviewloader/sdk/LICENSE.txt",
    "LICENSES/github.com_jchv_go-winloader/LICENSE.md",
    "LICENSES/golang.org_x_sys/LICENSE",
    "LICENSES/Go_LICENSE",
    "OKU_TR.txt",
}


class SiteBundleError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def verify_archive(data):
    if len(data) != ARCHIVE_BYTES or sha256(data) != ARCHIVE_SHA256:
        raise SiteBundleError("archive_identity_mismatch")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            names = [item.filename for item in members]
            if len(names) != len(set(names)) or set(names) != EXPECTED_MEMBERS:
                raise SiteBundleError("archive_member_set_mismatch")
            for item in members:
                path = pathlib.PurePosixPath(item.filename)
                mode = item.external_attr >> 16
                if (path.is_absolute() or ".." in path.parts or "\\" in item.filename
                        or stat.S_ISLNK(mode) or item.is_dir()
                        or not 0 <= item.file_size <= 32 << 20):
                    raise SiteBundleError("unsafe_archive_member")
            if archive.testzip() is not None:
                raise SiteBundleError("archive_crc_mismatch")
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        raise SiteBundleError("archive_format_invalid") from None


def read_archive(local_archive=None):
    if local_archive is not None:
        path = pathlib.Path(local_archive)
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_ARCHIVE_BYTES:
            raise SiteBundleError("local_archive_invalid")
        data = path.read_bytes()
    else:
        request = urllib.request.Request(ARCHIVE_URL, headers={"User-Agent": "KANUS-site-bundle"})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read(MAX_ARCHIVE_BYTES + 1)
    verify_archive(data)
    return data


def download_page():
    return """<!doctype html>
<html lang="tr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="description" content="KAN.US kaynak panelinin doğrulanmış Windows ve Linux indirmesi.">
<title>KAN.US kaynak paneli — indirme</title>
<style>body{{font:16px/1.65 system-ui;background:#10151f;color:#eff4fb;max-width:850px;margin:32px auto;padding:20px}}a{{color:#9ee6d5}}code,small{{overflow-wrap:anywhere}}.download{{display:inline-block;background:#9ee6d5;color:#10151f;padding:12px 18px;border-radius:8px;font-weight:700}}section{{border-top:1px solid #364152;margin-top:28px;padding-top:12px}}</style>
</head><body><main><h1>KAN.US kaynak paneli</h1>
<p>Yeni Windows/Linux istemcisi · <strong>Sürüm adayı</strong></p>
<p>Dosya ekleri, üretim durumu, proje dosyalarını inceleyerek uygulama ve seçilebilir HTTP MCP/uygulama bağlantı profilleri.</p>
<p><a class="download" href="{archive}" download>Windows ve Linux paketini indir · ZIP</a></p>
<p>{size} bayt · SHA256<br><small>{digest}</small></p>
<p>Windows'ta ZIP'i açıp <code>KANUS-source-panel-windows-amd64.exe</code> dosyasını çalıştırın. Microsoft Edge WebView2 Runtime gerekir. Linux ikilisi <code>--headless</code> ile yerel arayüz adresini gösterir. Kullanım ve üçüncü taraf lisansları ZIP içindedir.</p>
<section><h2>Kapsam ve doğrulama</h2>
<p>Bu istemci tam kaynaklarıyla geliştirilmiştir. Mevcut US-panel uygulamasıyla ayrı bir pakettir; eski indirmeler korunur. Model yanıtı tamamen doğrulanmadan proje dosyaları uygulanmaz.</p>
<p>Windows/Linux birim testleri ve taklit sunucularla tarayıcı akışları geçti. Yeni EXE'nin gerçek Windows arayüzü, gerçek model ve müşteri ödeme/lisans zinciri kabulü henüz tamamlanmadı. Bu indirme ticari son sürüm onayı değildir.</p>
<p>Fiyatlar, lisans ve erişim koşulları için <a href="https://shop.kanus.org/collections/all">mağazadaki güncel paketleri</a> inceleyin.</p>
<p>Kaynak commit: <code>{commit}</code></p>
<p><a href="{source}">Tam kaynak</a> · <a href="{release}">Yayın ve doğrulama kapsamı</a> · <a href="manifest.json">Makine manifesti</a> · <a href="SHA256SUMS.txt">SHA256 listesi</a></p>
</section><p><a href="/downloads/">Önceki panel indirmeleri</a> · <a href="/">Ana sayfa</a></p></main></body></html>
""".format(archive=html.escape(ARCHIVE_NAME, quote=True), size=ARCHIVE_BYTES,
           digest=ARCHIVE_SHA256, commit=SOURCE_COMMIT,
           source=html.escape(REPOSITORY + "/tree/" + SOURCE_COMMIT, quote=True),
           release=html.escape(RELEASE_URL, quote=True))


def safe_directory(path, create=False):
    """Reject symlink parents before any bundle write; never infer a webroot."""
    path = pathlib.Path(path)
    if ".." in path.parts:
        raise SiteBundleError("output_parent_traversal")
    path = path.absolute()
    current = pathlib.Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise SiteBundleError("output_symlink_forbidden")
        if current.exists():
            if not current.is_dir():
                raise SiteBundleError("output_not_directory")
        elif create:
            current.mkdir()
        else:
            raise SiteBundleError("output_directory_missing")
    return path


def build(output, data):
    verify_archive(data)
    output = safe_directory(output)
    downloads = safe_directory(output / "downloads", create=True)
    destination = downloads / "source-panel"
    if destination.exists() or destination.is_symlink():
        raise SiteBundleError("destination_already_exists")
    temporary = pathlib.Path(tempfile.mkdtemp(prefix=".source-panel-", dir=downloads))
    try:
        (temporary / ARCHIVE_NAME).write_bytes(data)
        (temporary / "index.html").write_text(download_page(), encoding="utf-8")
        manifest = {
            "schema_version": 1, "source_commit": SOURCE_COMMIT, "channel": "prerelease",
            "commercial_ready": False, "archive": ARCHIVE_NAME, "archive_bytes": len(data),
            "archive_sha256": ARCHIVE_SHA256, "release_url": RELEASE_URL,
            "source_url": REPOSITORY + "/tree/" + SOURCE_COMMIT,
            "site_path": "/downloads/source-panel/", "server_deployment_sent": False,
            "old_downloads_changed": False, "root_frontend_changed": False,
            "native_windows_gui": "NOT TESTED", "live_model": "NOT TESTED",
            "paid_customer_chain": "NOT VERIFIED",
        }
        (temporary / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        sums = "".join(sha256((temporary / name).read_bytes()) + "  " + name + "\n"
                       for name in [ARCHIVE_NAME, "index.html", "manifest.json"])
        (temporary / "SHA256SUMS.txt").write_text(sums, encoding="ascii")
        for item in temporary.iterdir():
            item.chmod(0o644)
        temporary.chmod(0o755)
        os.rename(temporary, destination)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=pathlib.Path,
                        help="Existing local staging directory; never the inferred server root")
    parser.add_argument("--archive", type=pathlib.Path, help="Use the pinned ZIP locally without downloading")
    args = parser.parse_args()
    destination = build(args.output, read_archive(args.archive))
    print(json.dumps({"site_bundle": "PREPARED", "directory": str(destination),
                      "site_path": "/downloads/source-panel/", "archive_sha256": ARCHIVE_SHA256,
                      "server_deployment_sent": False, "commercial_ready": False}))


if __name__ == "__main__":
    try:
        main()
    except SiteBundleError as error:
        raise SystemExit("SITE_BUNDLE_BLOCKED: " + str(error))
