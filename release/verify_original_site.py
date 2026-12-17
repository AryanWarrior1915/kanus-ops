"""Read-only HTTPS acceptance for the published original .12 site correction."""
import argparse
import datetime
import hashlib
import json
import os
import pathlib
import ssl
import urllib.error
import urllib.request
import uuid

import build_original_site as site


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def expected_publication(snapshot_directory=None):
    """Derive expected bytes from the committed, hash-pinned public snapshot."""
    if snapshot_directory is None:
        snapshot_directory = pathlib.Path(__file__).resolve().parents[1] / "website/original-12-snapshot"
    snapshot = site.load_snapshot(snapshot_directory)
    javascript, _ = site.patch_commercial_copy(snapshot[site.ORIGINAL_JS])
    asset = "assets/index-uscommerce-release12-" + site.sha256(javascript)[:12] + ".js"
    old_reference = ("/" + site.ORIGINAL_JS).encode("ascii")
    if snapshot["index.html"].count(old_reference) != 1:
        raise site.OriginalSiteError("original_script_reference_mismatch")
    html = snapshot["index.html"].replace(old_reference, ("/" + asset).encode("ascii"))
    expected = {path: html for path in ("/", "/us", "/contact", "/news", "/applications")}
    expected["/" + asset] = javascript
    expected["/" + site.ORIGINAL_CSS] = snapshot[site.ORIGINAL_CSS]
    links_preserved = all(link.encode("ascii") in javascript for link in site.ORIGINAL_LINKS)
    return expected, {"new_asset": "/" + asset, "original_links_in_expected_asset": links_preserved}


def public_opener():
    # build_opener supplies the normal environment-aware ProxyHandler. Do not
    # replace it with an empty proxy map; TLS verification remains the default.
    return urllib.request.build_opener(
        NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context())
    )


def inspect_route(transport, path, expected):
    query = "?kanus_release_probe=" + uuid.uuid4().hex
    request = urllib.request.Request(
        site.ORIGIN + path + query,
        headers={"User-Agent": "KANUS-original-site-verifier", "Cache-Control": "no-cache", "Pragma": "no-cache"},
        method="GET",
    )
    result = {"path": path, "expected_sha256": site.sha256(expected), "http_status": None,
              "bytes_observed": 0, "sha256": None, "matches_expected": False}
    try:
        with transport.open(request, timeout=30) as response:
            result["http_status"] = response.status
            if response.status != 200:
                result["error_code"] = "http_status_not_200"
                return result
            body = response.read(len(expected) + 1)
        result["bytes_observed"] = len(body)
        if len(body) > len(expected):
            # This is a lower bound, not a claim about the total response size
            # or the hash of bytes deliberately not downloaded.
            result["response_size_is_lower_bound"] = True
            result["error_code"] = "response_too_large"
            return result
        result["sha256"] = hashlib.sha256(body).hexdigest()
        result["matches_expected"] = result["sha256"] == result["expected_sha256"]
        if not result["matches_expected"]:
            result["error_code"] = "body_identity_mismatch"
    except urllib.error.HTTPError as error:
        result["http_status"] = error.code
        result["error_code"] = "http_redirect_refused" if 300 <= error.code < 400 else "http_status_not_200"
    except TimeoutError:
        result["error_code"] = "request_timeout"
    except (urllib.error.URLError, OSError):
        # Never return raw provider/network errors: they can include proxy or
        # authentication details supplied by the execution environment.
        result["error_code"] = "network_error"
    return result


def verify_site(transport=None, publication=None):
    expected, metadata = publication if publication is not None else expected_publication()
    transport = transport if transport is not None else public_opener()
    routes = [inspect_route(transport, path, body) for path, body in expected.items()]
    asset_matches = next(row["matches_expected"] for row in routes if row["path"] == metadata["new_asset"])
    return {
        "schema_version": 1,
        "checked_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "origin": site.ORIGIN,
        "scope": "Public HTTPS route and asset byte identities only",
        "public_site_acceptance": "PASS" if all(row["matches_expected"] for row in routes) else "FAIL",
        "source_snapshot_pinned": True,
        "new_asset": metadata["new_asset"],
        "routes": routes,
        "original_download_link_strings_preserved": bool(asset_matches and metadata["original_links_in_expected_asset"]),
        "download_binary_hashes": "NOT TESTED BY THIS COMMAND",
        "desktop_acceptance": "NOT TESTED BY THIS COMMAND",
        "browser_gui": "NOT TESTED BY THIS COMMAND",
        "paid_customer_acceptance": "NOT TESTED BY THIS COMMAND",
        "model_request_sent": False,
        "site_write_sent": False,
        "commercial_ready": False,
    }


def write_report(path, report):
    """Write only to an explicit new local report, without following symlinks."""
    path = pathlib.Path(path)
    if ".." in path.parts:
        raise site.OriginalSiteError("report_parent_traversal_forbidden")
    parent = site.checked_directory(path.absolute().parent)
    target = parent / path.name
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    with os.fdopen(os.open(target, flags, 0o644), "w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=pathlib.Path, help="New local JSON report; an existing file is never replaced")
    args = parser.parse_args()
    try:
        report = verify_site()
        if args.report is not None:
            write_report(args.report, report)
    except (site.OriginalSiteError, OSError, ValueError):
        print(json.dumps({"public_site_acceptance": "FAIL", "error_code": "local_verifier_input_invalid",
                          "site_write_sent": False, "commercial_ready": False}))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["public_site_acceptance"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
