"""Prepare minimal copy corrections for the existing kanus.org .12 SPA."""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import tempfile
import urllib.request

ORIGIN = "https://kanus.org"
ORIGINAL_JS = "assets/index-uscommerce-attachments-456ae8f41624.js"
ORIGINAL_CSS = "assets/index-BaRMt_G_.css"
SOURCE_PINS = {
    "index.html": (1605, "ffb19ef2f42878b9cdaa3d15a944215ae41c76e7ca097c0a5b979bc31ad109d7"),
    ORIGINAL_JS: (253881, "456ae8f4162465fd26c7fb2630bad8d8cd9edb9fe1dbc2b63098fc9b2fd51860"),
    ORIGINAL_CSS: (3201, "1ce344595d72a98b2ea2f25037a44a4b7465748930050ad75bfaf41de0bdf647"),
}
ORIGINAL_LINKS = {
    "/downloads/US-panel-2026.11.06.12-attachments-windows-amd64-7a826392097b.exe",
    "/downloads/US-panel-2026.11.06.12-attachments-linux-amd64-7107b16a32c7.tar.gz",
}
COPY_PATTERN = re.compile(r'(appsIntro|usIntro|usCard):("(?:\\.|[^"\\])*")')
LANGUAGES = ("en", "tr", "de", "ru")
KEYS = ("appsIntro", "usIntro", "usCard")
REPLACEMENTS = {
    "en": {
        "appsIntro": "US.exe is the Windows application. Review current license packages, prices and usage terms in the KAN.US store.",
        "usIntro": "Download US Panel .12 and review license options at shop.kanus.org. Delivery and activation conditions are listed with each product.",
        "usCard": "KAN.US commercial access. Review current license and usage packages in the store; contact support@kanus.org for help.",
    },
    "tr": {
        "appsIntro": "US.exe Windows uygulamasıdır. Güncel lisans paketlerini, fiyatları ve kullanım koşullarını KAN.US mağazasında inceleyin.",
        "usIntro": "US Panel .12'yi indirin ve shop.kanus.org adresindeki lisans seçeneklerini inceleyin. Teslim ve etkinleştirme koşulları ilgili ürün sayfasında açıklanır.",
        "usCard": "KAN.US ticari erişimi. Güncel lisans ve kullanım paketlerini mağazada inceleyin; yardım için support@kanus.org adresine yazın.",
    },
    "de": {
        "appsIntro": "US.exe ist die Windows-Anwendung. Aktuelle Lizenzpakete, Preise und Nutzungsbedingungen finden Sie im KAN.US-Shop.",
        "usIntro": "Laden Sie US Panel .12 herunter und prüfen Sie die Lizenzangebote auf shop.kanus.org. Die Bedingungen für Bereitstellung und Aktivierung stehen auf der jeweiligen Produktseite.",
        "usCard": "Kommerzieller Zugang zu KAN.US. Aktuelle Lizenz- und Nutzungspakete finden Sie im Shop. Bei Fragen schreiben Sie an support@kanus.org.",
    },
    "ru": {
        "appsIntro": "US.exe — приложение для Windows. Актуальные лицензии, цены и условия использования представлены в магазине KAN.US.",
        "usIntro": "Скачайте US Panel .12 и ознакомьтесь с вариантами лицензий на shop.kanus.org. Условия предоставления и активации указаны на странице каждого продукта.",
        "usCard": "Коммерческий доступ к KAN.US. Актуальные лицензии и пакеты использования доступны в магазине. По вопросам обращайтесь на support@kanus.org.",
    },
}


class OriginalSiteError(Exception):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def checked_directory(path):
    path = pathlib.Path(path)
    if ".." in path.parts:
        raise OriginalSiteError("parent_traversal_forbidden")
    path = path.absolute()
    current = pathlib.Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        if current.is_symlink():
            raise OriginalSiteError("symlink_path_forbidden")
        if not current.is_dir():
            raise OriginalSiteError("directory_missing")
    return path


def verify_snapshot(snapshot):
    if set(snapshot) != set(SOURCE_PINS):
        raise OriginalSiteError("snapshot_file_set_mismatch")
    for name, (size, digest) in SOURCE_PINS.items():
        data = snapshot[name]
        if len(data) != size or sha256(data) != digest:
            raise OriginalSiteError("source_identity_mismatch:" + name)
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise OriginalSiteError("source_utf8_invalid") from None


def load_snapshot(directory=None):
    root = checked_directory(directory) if directory is not None else None
    result = {}
    for name, (size, _) in SOURCE_PINS.items():
        if root is not None:
            path = root / name
            checked_directory(path.parent)
            if path.is_symlink() or not path.is_file() or path.stat().st_size > size:
                raise OriginalSiteError("snapshot_file_invalid:" + name)
            data = path.read_bytes()
        else:
            url = ORIGIN + ("/" if name == "index.html" else "/" + name)
            request = urllib.request.Request(url, headers={"User-Agent": "KANUS-original-site-release"})
            with urllib.request.urlopen(request, timeout=45) as response:
                data = response.read(size + 1)
        result[name] = data
    verify_snapshot(result)
    return result


def patch_commercial_copy(source):
    """Replace twelve JSON string values; every other source byte is retained."""
    text = source.decode("utf-8")
    matches = list(COPY_PATTERN.finditer(text))
    expected = [(language, key) for language in LANGUAGES for key in KEYS]
    if len(matches) != len(expected) or [m.group(1) for m in matches] != [key for _, key in expected]:
        raise OriginalSiteError("commercial_copy_shape_mismatch")
    pieces, cursor = [], 0
    changes = []
    for match, (language, key) in zip(matches, expected):
        old = match.group(2)
        try:
            json.loads(old)
        except (ValueError, TypeError):
            raise OriginalSiteError("commercial_copy_json_invalid") from None
        new = json.dumps(REPLACEMENTS[language][key], ensure_ascii=False)
        pieces.extend((text[cursor:match.start(2)], new))
        changes.append({"language": language, "key": key})
        cursor = match.end(2)
    pieces.append(text[cursor:])
    patched = "".join(pieces)
    old_links = set(re.findall(r'/downloads/[^"\s<>]+', text))
    new_links = set(re.findall(r'/downloads/[^"\s<>]+', patched))
    if old_links != ORIGINAL_LINKS or new_links != old_links:
        raise OriginalSiteError("original_download_links_changed")
    return patched.encode("utf-8"), changes


def prepare(output, snapshot):
    verify_snapshot(snapshot)
    patched, changes = patch_commercial_copy(snapshot[ORIGINAL_JS])
    new_asset = "assets/index-uscommerce-release12-" + sha256(patched)[:12] + ".js"
    old_reference = b'/' + ORIGINAL_JS.encode("ascii")
    new_reference = b'/' + new_asset.encode("ascii")
    original_html = snapshot["index.html"]
    if original_html.count(old_reference) != 1:
        raise OriginalSiteError("original_script_reference_mismatch")
    new_html = original_html.replace(old_reference, new_reference)
    if new_html.replace(new_reference, old_reference) != original_html:
        raise OriginalSiteError("html_scope_mismatch")
    output = pathlib.Path(output)
    if ".." in output.parts:
        raise OriginalSiteError("parent_traversal_forbidden")
    parent = checked_directory(output.absolute().parent)
    output = parent / output.name
    if output.exists() or output.is_symlink():
        raise OriginalSiteError("output_already_exists")
    temporary = pathlib.Path(tempfile.mkdtemp(prefix=".original-site-", dir=parent))
    try:
        files = {
            "public_html/index.html": new_html,
            "public_html/" + new_asset: patched,
            # Unchanged CSS is included for complete offline rendering; it needs no live upload.
            "public_html/" + ORIGINAL_CSS: snapshot[ORIGINAL_CSS],
            **{"rollback/" + name: data for name, data in snapshot.items()},
        }
        manifest = {
            "schema_version": 1, "status": "PREPARED", "server_deployment_sent": False,
            "original_product_version": "2026.11.06.12", "desktop_binaries_changed": False,
            "commercial_ready": False, "paid_customer_acceptance": "OPEN",
            "source_pins": {name: {"bytes": size, "sha256": digest}
                            for name, (size, digest) in SOURCE_PINS.items()},
            "new_asset": "/" + new_asset, "new_asset_sha256": sha256(patched),
            "new_index_sha256": sha256(new_html), "commercial_copy_changes": changes,
            "only_javascript_changes": "12 JSON string values",
            "only_html_change": "module script src", "css_changed": False,
            "original_download_links_preserved": sorted(ORIGINAL_LINKS),
            "download_metadata_changed": False, "api_configuration_changed": False,
            "experimental_panel_included": False,
            "upload_order": ["public_html/" + new_asset, "public_html/index.html"],
            "rollback": "Restore rollback/index.html; leave previous original asset and CSS in place",
        }
        files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        for name, data in files.items():
            path = temporary / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o644)
        sums = "".join(sha256(data) + "  " + name + "\n" for name, data in sorted(files.items()))
        (temporary / "SHA256SUMS.txt").write_text(sums, encoding="ascii")
        (temporary / "SHA256SUMS.txt").chmod(0o644)
        for directory in sorted((p for p in temporary.rglob("*") if p.is_dir()), reverse=True):
            directory.chmod(0o755)
        temporary.chmod(0o755)
        os.rename(temporary, output)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=pathlib.Path, help="New local package directory")
    parser.add_argument("--snapshot", type=pathlib.Path, help="Pinned public index.html and assets/ files, offline")
    args = parser.parse_args()
    result = prepare(args.output, load_snapshot(args.snapshot))
    print(json.dumps({"original_site_release": result["status"], "directory": str(args.output.absolute()),
                      "new_asset": result["new_asset"], "new_asset_sha256": result["new_asset_sha256"],
                      "desktop_binaries_changed": False, "server_deployment_sent": False,
                      "commercial_ready": False}))


if __name__ == "__main__":
    try:
        main()
    except OriginalSiteError as error:
        raise SystemExit("ORIGINAL_SITE_BLOCKED: " + str(error))
