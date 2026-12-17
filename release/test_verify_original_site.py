import io
import json
import pathlib
import unittest
import urllib.error

import verify_original_site as verifier


class Response(io.BytesIO):
    status = 200

    def __init__(self, body):
        super().__init__(body)
        self.read_sizes = []

    def read(self, count=-1):
        self.read_sizes.append(count)
        return super().read(count)


class Transport:
    def __init__(self, contents, errors=None):
        self.contents = contents
        self.errors = errors or {}
        self.requests = []
        self.responses = {}

    def open(self, request, timeout):
        self.requests.append(request)
        path = request.full_url.removeprefix(verifier.site.ORIGIN).split("?", 1)[0]
        if path in self.errors:
            raise self.errors[path]
        response = Response(self.contents[path])
        self.responses[path] = response
        return response


class LiveSiteVerifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.publication = verifier.expected_publication()

    def test_pinned_current_site_passes_using_only_uncached_gets(self):
        expected, _ = self.publication
        transport = Transport(expected)
        first = verifier.verify_site(transport, self.publication)
        second = verifier.verify_site(transport, self.publication)
        self.assertEqual(first["public_site_acceptance"], "PASS")
        self.assertTrue(first["original_download_link_strings_preserved"])
        self.assertFalse(first["commercial_ready"])
        self.assertFalse(first["model_request_sent"])
        self.assertFalse(first["site_write_sent"])
        self.assertEqual({r["path"] for r in first["routes"]}, {
            "/", "/us", "/contact", "/news", "/applications",
            self.publication[1]["new_asset"], "/" + verifier.site.ORIGINAL_CSS,
        })
        self.assertEqual(second["public_site_acceptance"], "PASS")
        self.assertEqual(len({r.full_url for r in transport.requests}), 14)
        for request in transport.requests:
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.get_header("Cache-control"), "no-cache")
            self.assertEqual(request.get_header("Pragma"), "no-cache")
            self.assertIsNone(request.get_header("Authorization"))
            self.assertIsNone(request.data)

    def test_old_root_or_changed_route_cannot_pass(self):
        expected, _ = self.publication
        for path, changed in [
            ("/", verifier.site.load_snapshot(
                pathlib.Path(__file__).resolve().parents[1] / "website/original-12-snapshot"
            )["index.html"]),
            ("/us", b"!" + expected["/us"][1:]),
        ]:
            with self.subTest(path=path):
                contents = {**expected, path: changed}
                report = verifier.verify_site(Transport(contents), self.publication)
                self.assertEqual(report["public_site_acceptance"], "FAIL")
                row = next(r for r in report["routes"] if r["path"] == path)
                self.assertFalse(row["matches_expected"])

    def test_changed_asset_rejects_download_link_preservation_claim(self):
        expected, metadata = self.publication
        asset = metadata["new_asset"]
        contents = {**expected, asset: b"!" + expected[asset][1:]}
        report = verifier.verify_site(Transport(contents), self.publication)
        self.assertEqual(report["public_site_acceptance"], "FAIL")
        self.assertFalse(report["original_download_link_strings_preserved"])

    def test_response_is_bounded_and_partial_hash_is_not_reported(self):
        expected, _ = self.publication
        transport = Transport({**expected, "/": expected["/"] + b"x" * 10000})
        report = verifier.verify_site(transport, self.publication)
        self.assertEqual(transport.responses["/"].read_sizes, [len(expected["/"]) + 1])
        row = report["routes"][0]
        self.assertEqual(row["error_code"], "response_too_large")
        self.assertTrue(row["response_size_is_lower_bound"])
        self.assertIsNone(row["sha256"])

    def test_network_error_never_discloses_private_error_text(self):
        expected, _ = self.publication
        transport = Transport(expected, {"/": urllib.error.URLError("Bearer PRIVATE_NETWORK_DETAIL")})
        report = verifier.verify_site(transport, self.publication)
        self.assertEqual(report["public_site_acceptance"], "FAIL")
        self.assertEqual(report["routes"][0]["error_code"], "network_error")
        self.assertNotIn("PRIVATE_NETWORK_DETAIL", json.dumps(report))
        self.assertIn("NOT TESTED", report["paid_customer_acceptance"])

    def test_redirect_is_a_failed_route_not_a_success(self):
        expected, _ = self.publication
        error = urllib.error.HTTPError("https://untrusted.invalid/PRIVATE_DETAIL", 302, "PRIVATE_DETAIL", {}, None)
        transport = Transport(expected, {"/": error})
        report = verifier.verify_site(transport, self.publication)
        self.assertEqual(report["public_site_acceptance"], "FAIL")
        self.assertEqual(report["routes"][0]["http_status"], 302)
        self.assertEqual(report["routes"][0]["error_code"], "http_redirect_refused")
        self.assertNotIn("PRIVATE_DETAIL", json.dumps(report))


if __name__ == "__main__":
    unittest.main()
