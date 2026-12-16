import copy
import contextlib
import io
import pathlib
import tempfile
import unittest
import urllib.error
import urllib.parse
import zipfile
from unittest import mock

import publish_candidate as release

SHA = "a" * 40


class FakeAPI:
    def __init__(self):
        self.sha = SHA
        self.runs = [{"id": 7, "head_sha": SHA, "head_branch": "main", "event": "push",
                      "conclusion": "success", "head_repository": {"full_name": release.REPOSITORY}}]
        self.release = None
        self.tag_sha = SHA
        self.writes = []
        self.corrupt_upload = False

    def request(self, method, path, value=None, data=None, upload=False):
        if method == "GET":
            if path == "/git/ref/heads/main":
                return {"object": {"sha": self.sha}}
            if path.startswith("/git/ref/tags/"):
                return {"object": {"sha": self.tag_sha}} if self.tag_sha else None
            if path.startswith("/actions/workflows/"):
                return {"workflow_runs": self.runs}
            if path.startswith("/releases/tags/"):
                return self.release
        self.writes.append((method, path, value))
        if method == "POST" and path == "/git/refs":
            self.tag_sha = value["sha"]
            return {"object": {"sha": self.tag_sha}}
        if method == "POST" and path == "/releases":
            self.release = dict(value, id=3, assets=[])
            return self.release
        if upload:
            name = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)["name"][0]
            asset = {"name": name, "size": len(data), "digest": "sha256:" + release.digest(data)}
            if self.corrupt_upload:
                asset["digest"] = "sha256:" + "0" * 64
            self.release["assets"].append(asset)
            return asset
        if method == "PATCH":
            self.release.update(value)
            return self.release
        raise AssertionError("unexpected fixture API request")


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.asset = self.root / "fixture.zip"
        self.asset.write_bytes(b"fixture-release-asset")
        self.api = FakeAPI()

    def manifest(self):
        return {"channel": "prerelease", "commercial_ready": False, "source_commit": SHA,
                "release_tag": "candidate-20261216-" + SHA[:12], "ci": release.verified_ci(self.api, SHA)}

    def archive(self, filename="US-panel.exe", body=b"MZfixture"):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr(filename, body)
        data = out.getvalue()
        distribution = release.Distribution("fixture.zip", release.digest(data), release.digest(b"MZfixture"), "windows")
        return data, distribution

    def test_changed_download_is_rejected_before_archive_inspection(self):
        data, distribution = self.archive()
        with self.assertRaisesRegex(release.ReleaseError, "distribution_checksum_mismatch"):
            release.verify_distribution(data + b"changed", distribution)

    def test_matching_archive_cannot_hide_a_different_binary(self):
        data, distribution = self.archive(body=b"another-binary")
        with self.assertRaisesRegex(release.ReleaseError, "embedded_binary_identity_mismatch"):
            release.verify_distribution(data, distribution)

    def test_safe_distribution_has_both_outer_and_inner_identity(self):
        data, distribution = self.archive()
        release.verify_distribution(data, distribution)

    def test_archive_paths_are_never_trusted_for_extraction(self):
        for name in ["../panel.exe", "/panel.exe", "C:\\panel.exe"]:
            with self.subTest(name=name):
                data, distribution = self.archive(filename=name)
                with self.assertRaisesRegex(release.ReleaseError, "unsafe_archive_path"):
                    release.verify_distribution(data, distribution)

    def download_fixture(self, body=b"MZfixture"):
        data, fixture = self.archive(body=body)
        distribution = release.Distribution(release.DISTRIBUTIONS[0].name,
                                            fixture.sha256, fixture.binary_sha256, "windows")
        return data, distribution

    def test_public_network_failure_uses_only_exact_pinned_verified_mirror(self):
        for first_failure in [urllib.error.URLError("private transport reason"), TimeoutError("private timeout")]:
            with self.subTest(failure=type(first_failure).__name__):
                data, distribution = self.download_fixture()
                with mock.patch.object(release, "DISTRIBUTIONS", (distribution,)), \
                        mock.patch.object(release.urllib.request, "urlopen", side_effect=[first_failure, io.BytesIO(data)]) as fetch, \
                        contextlib.redirect_stdout(io.StringIO()) as log:
                    self.assertEqual(release.download_distribution(distribution), data)
                requests = [call.args[0] for call in fetch.call_args_list]
                self.assertEqual([r.full_url for r in requests], [
                    "https://kanus.org/downloads/" + distribution.name,
                    "https://github.com/AryanWarrior1915/kanus-ops/releases/download/"
                    "candidate-20261216-34e01a57ae46/" + distribution.name,
                ])
                self.assertTrue(all(not r.has_header("Authorization") for r in requests))
                self.assertNotIn("private", log.getvalue())

    def test_download_checksum_mismatch_never_falls_back(self):
        data, distribution = self.download_fixture()
        with mock.patch.object(release, "DISTRIBUTIONS", (distribution,)), \
                mock.patch.object(release.urllib.request, "urlopen", return_value=io.BytesIO(data + b"changed")) as fetch, \
                contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(release.ReleaseError, "distribution_checksum_mismatch"):
            release.download_distribution(distribution)
        self.assertEqual(fetch.call_count, 1)

    def test_http_rejection_never_falls_back_even_for_auth_or_rate_limit(self):
        _, distribution = self.download_fixture()
        for status in [401, 403, 429, 503]:
            with self.subTest(status=status):
                error = urllib.error.HTTPError("https://kanus.org/downloads/public.zip", status,
                                               "private response reason", {}, None)
                with mock.patch.object(release, "DISTRIBUTIONS", (distribution,)), \
                        mock.patch.object(release.urllib.request, "urlopen", side_effect=error) as fetch, \
                        contextlib.redirect_stdout(io.StringIO()), \
                        self.assertRaisesRegex(release.ReleaseError, "^distribution_primary_http_" + str(status) + "$"):
                    release.download_distribution(distribution)
                self.assertEqual(fetch.call_count, 1)

    def test_second_public_source_network_failure_has_only_safe_reason(self):
        _, distribution = self.download_fixture()
        with mock.patch.object(release, "DISTRIBUTIONS", (distribution,)), \
                mock.patch.object(release.urllib.request, "urlopen", side_effect=[
                    urllib.error.URLError("private primary reason"),
                    urllib.error.URLError("private mirror reason"),
                ]) as fetch, contextlib.redirect_stdout(io.StringIO()) as log, \
                self.assertRaisesRegex(release.ReleaseError, "^distribution_mirror_network_error$"):
            release.download_distribution(distribution)
        self.assertEqual(fetch.call_count, 2)
        self.assertNotIn("private", log.getvalue())

    def test_mirror_archive_must_still_match_the_embedded_binary_pin(self):
        data, distribution = self.download_fixture(body=b"another-binary")
        with mock.patch.object(release, "DISTRIBUTIONS", (distribution,)), \
                mock.patch.object(release.urllib.request, "urlopen", side_effect=[
                    urllib.error.URLError("network failure"), io.BytesIO(data),
                ]) as fetch, contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(release.ReleaseError, "embedded_binary_identity_mismatch"):
            release.download_distribution(distribution)
        self.assertEqual(fetch.call_count, 2)

    def test_authenticated_github_requests_never_use_public_download_fallback(self):
        api = release.GitHub("fixture-token-not-valid")
        with mock.patch.object(api.opener, "open", side_effect=urllib.error.URLError("network failure")) as request, \
                mock.patch.object(release, "download_distribution") as download, \
                self.assertRaises(urllib.error.URLError):
            api.request("GET", "/git/ref/heads/main")
        self.assertEqual(request.call_count, 1)
        download.assert_not_called()

    def test_explicit_mirror_fetches_the_same_pinned_bytes_without_touching_origin(self):
        data, distribution = self.download_fixture()
        with mock.patch.object(release, "DISTRIBUTIONS", (distribution,)), \
                mock.patch.object(release.urllib.request, "urlopen", return_value=io.BytesIO(data)) as fetch, \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(release.download_distribution(distribution, prefer_mirror=True), data)
        self.assertEqual(fetch.call_count, 1)
        request = fetch.call_args.args[0]
        self.assertEqual(request.full_url, "https://github.com/AryanWarrior1915/kanus-ops/releases/download/"
                         "candidate-20261216-34e01a57ae46/" + distribution.name)
        self.assertFalse(request.has_header("Authorization"))

    def test_explicit_mirror_does_not_hide_corruption_or_permission_denial(self):
        data, distribution = self.download_fixture()
        with mock.patch.object(release, "DISTRIBUTIONS", (distribution,)), \
                mock.patch.object(release.urllib.request, "urlopen", return_value=io.BytesIO(data + b"changed")) as fetch, \
                contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(release.ReleaseError, "distribution_checksum_mismatch"):
            release.download_distribution(distribution, prefer_mirror=True)
        self.assertEqual(fetch.call_count, 1)
        denied = urllib.error.HTTPError("https://github.com/pinned-public-asset", 403, "suppressed", {}, None)
        with mock.patch.object(release, "DISTRIBUTIONS", (distribution,)), \
                mock.patch.object(release.urllib.request, "urlopen", side_effect=denied) as fetch, \
                contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(release.ReleaseError, "^distribution_mirror_http_403$"):
            release.download_distribution(distribution, prefer_mirror=True)
        self.assertEqual(fetch.call_count, 1)

    def test_stale_main_cannot_publish(self):
        self.api.sha = "b" * 40
        with self.assertRaisesRegex(release.ReleaseError, "source_is_not_current_main"):
            release.verified_ci(self.api, SHA)
        self.assertEqual(self.api.writes, [])

    def test_ci_must_match_source_repository_branch_event_and_success(self):
        cases = [{"head_sha": "b" * 40}, {"head_branch": "feature"}, {"event": "pull_request"},
                 {"conclusion": "failure"}, {"head_repository": {"full_name": "other/kanus-ops"}}]
        original = copy.deepcopy(self.api.runs[0])
        for change in cases:
            with self.subTest(change=change):
                self.api.runs = [dict(original, **change)]
                with self.assertRaisesRegex(release.ReleaseError, "matching_main_ci_not_passed"):
                    release.verified_ci(self.api, SHA)
                self.assertEqual(self.api.writes, [])

    def test_failed_asset_verification_leaves_release_unpublished(self):
        self.api.corrupt_upload = True
        with self.assertRaisesRegex(release.ReleaseError, "uploaded_asset_identity_mismatch"):
            release.publish(self.api, self.manifest(), [self.asset])
        self.assertTrue(self.api.release["draft"])
        self.assertFalse(any(method == "PATCH" for method, _, _ in self.api.writes))

    def test_publish_is_prerelease_and_idempotent_after_verification(self):
        manifest = self.manifest()
        self.api.tag_sha = None
        result = release.publish(self.api, manifest, [self.asset])
        self.assertEqual(result["channel"], "prerelease")
        self.assertFalse(result["commercial_ready"])
        self.assertTrue(self.api.release["prerelease"])
        self.assertFalse(self.api.release["draft"])
        self.assertEqual(self.api.release["make_latest"], "false")
        self.assertEqual(self.api.tag_sha, SHA)
        writes = len(self.api.writes)
        self.assertEqual(release.publish(self.api, manifest, [self.asset]), result)
        self.assertEqual(len(self.api.writes), writes)

    def test_existing_tag_for_a_different_commit_is_not_overwritten(self):
        self.api.tag_sha = "b" * 40
        with self.assertRaisesRegex(release.ReleaseError, "release_tag_identity_mismatch"):
            release.publish(self.api, self.manifest(), [self.asset])
        self.assertEqual(self.api.writes, [])

    def test_stable_claim_cannot_bypass_missing_acceptance(self):
        manifest = self.manifest()
        manifest["commercial_ready"] = True
        with self.assertRaisesRegex(release.ReleaseError, "stable_release_not_authorized_by_evidence"):
            release.publish(self.api, manifest, [self.asset])
        self.assertEqual(self.api.writes, [])

    def test_modified_checkout_is_not_packaged_as_the_commit(self):
        with mock.patch.object(release, "git", side_effect=[(SHA + "\n").encode(), b" M file.py\n"]):
            with self.assertRaisesRegex(release.ReleaseError, "checkout_not_clean"):
                release.verify_checkout(self.root, SHA)


if __name__ == "__main__":
    unittest.main()
