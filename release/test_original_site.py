import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import build_original_site as site


class OriginalSiteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        dictionaries = []
        for language in site.LANGUAGES:
            values = ",".join(key + ":" + json.dumps("obsolete " + language + " " + key) for key in site.KEYS)
            dictionaries.append(language + ":{" + values + "}")
        js = "const text={" + ",".join(dictionaries) + "};const preservedUnicode='öğüş İ Ж';\n"
        js += "const downloads=" + json.dumps(sorted(site.ORIGINAL_LINKS)) + ";\n"
        html = '<!doctype html><html><script type="module" src="/' + site.ORIGINAL_JS + '"></script></html>'
        self.snapshot = {"index.html": html.encode(), site.ORIGINAL_JS: js.encode(), site.ORIGINAL_CSS: b"body{color:teal}"}
        self.pins = {name: (len(data), site.sha256(data)) for name, data in self.snapshot.items()}

    def pinned_fixture(self):
        return mock.patch.object(site, "SOURCE_PINS", self.pins)

    def test_source_drift_fails_before_writing_a_package(self):
        changed = dict(self.snapshot)
        changed[site.ORIGINAL_CSS] += b"drift"
        with self.pinned_fixture(), self.assertRaisesRegex(site.OriginalSiteError, "source_identity_mismatch"):
            site.prepare(self.root / "result", changed)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_missing_or_additional_copy_field_is_rejected(self):
        for transform in [lambda s: s.replace(b"appsIntro", b"anotherKey", 1),
                          lambda s: s + b'\nconst extra={usCard:"unexpected"};']:
            changed = transform(self.snapshot[site.ORIGINAL_JS])
            with self.subTest(bytes=len(changed)), self.assertRaisesRegex(site.OriginalSiteError, "commercial_copy_shape_mismatch"):
                site.patch_commercial_copy(changed)

    def test_only_target_string_values_change_and_existing_links_remain_exact(self):
        old = self.snapshot[site.ORIGINAL_JS].decode()
        patched, changes = site.patch_commercial_copy(self.snapshot[site.ORIGINAL_JS])
        new = patched.decode()
        self.assertEqual(len(changes), 12)
        before = list(site.COPY_PATTERN.finditer(old))
        after = list(site.COPY_PATTERN.finditer(new))
        old_cursor = new_cursor = 0
        for left, right in zip(before, after):
            self.assertEqual(old[old_cursor:left.start(2)], new[new_cursor:right.start(2)])
            old_cursor, new_cursor = left.end(2), right.end(2)
        self.assertEqual(old[old_cursor:], new[new_cursor:])
        for link in site.ORIGINAL_LINKS:
            self.assertEqual(old.count(link), new.count(link))
        self.assertIn("öğüş İ Ж", new)
        self.assertNotIn("source-panel", new)

    def test_bundle_contains_exact_rollback_and_html_only_changes_script_reference(self):
        output = self.root / "result"
        with self.pinned_fixture():
            manifest = site.prepare(output, self.snapshot)
        for name, original in self.snapshot.items():
            self.assertEqual((output / "rollback" / name).read_bytes(), original)
        html = (output / "public_html/index.html").read_bytes()
        self.assertEqual(html.replace(manifest["new_asset"].encode(), ("/" + site.ORIGINAL_JS).encode()), self.snapshot["index.html"])
        self.assertEqual((output / "public_html" / site.ORIGINAL_CSS).read_bytes(), self.snapshot[site.ORIGINAL_CSS])
        self.assertFalse(manifest["commercial_ready"])
        self.assertFalse(manifest["experimental_panel_included"])
        self.assertFalse(manifest["server_deployment_sent"])
        for row in (output / "SHA256SUMS.txt").read_text().splitlines():
            expected, name = row.split("  ", 1)
            self.assertEqual(site.sha256((output / name).read_bytes()), expected)

    def test_symlink_parent_and_traversal_cannot_escape_output(self):
        outside = self.root / "outside"
        outside.mkdir()
        (self.root / "alias").symlink_to(outside, target_is_directory=True)
        for destination in [self.root / "alias/result", self.root / "outside/../result"]:
            with self.subTest(path=str(destination)), self.pinned_fixture(), self.assertRaises(site.OriginalSiteError):
                site.prepare(destination, self.snapshot)
        self.assertEqual(list(outside.iterdir()), [])

    def test_existing_directory_is_not_overwritten(self):
        existing = self.root / "result"
        existing.mkdir()
        (existing / "sentinel").write_bytes(b"preserve")
        with self.pinned_fixture(), self.assertRaisesRegex(site.OriginalSiteError, "output_already_exists"):
            site.prepare(existing, self.snapshot)
        self.assertEqual((existing / "sentinel").read_bytes(), b"preserve")

    def test_offline_snapshot_does_not_make_network_requests(self):
        for name, data in self.snapshot.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        with self.pinned_fixture(), mock.patch.object(site.urllib.request, "urlopen") as network:
            self.assertEqual(site.load_snapshot(self.root), self.snapshot)
        network.assert_not_called()

    @unittest.skipUnless(shutil.which("node"), "Node syntax checker unavailable")
    def test_utf8_patched_javascript_is_valid_module_syntax(self):
        data, _ = site.patch_commercial_copy(self.snapshot[site.ORIGINAL_JS])
        path = self.root / "patched.mjs"
        path.write_bytes(data)
        result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
