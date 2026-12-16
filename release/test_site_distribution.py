import io
import json
import pathlib
import tempfile
import unittest
import zipfile
from unittest import mock

import build_site_distribution as site


class SiteDistributionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            for name in sorted(site.EXPECTED_MEMBERS):
                archive.writestr(name, b"non-executable test fixture")
        self.archive = stream.getvalue()

    def pinned_fixture(self, data=None):
        data = self.archive if data is None else data
        return mock.patch.multiple(site, ARCHIVE_SHA256=site.sha256(data), ARCHIVE_BYTES=len(data))

    def test_tamper_fails_before_output_changes(self):
        with self.pinned_fixture(), self.assertRaisesRegex(site.SiteBundleError, "archive_identity_mismatch"):
            site.build(self.root, self.archive + b"changed")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_additive_package_preserves_existing_downloads_and_does_not_extract_binaries(self):
        old = self.root / "downloads" / "legacy.exe"
        old.parent.mkdir()
        old.write_bytes(b"unchanged legacy binary")
        with self.pinned_fixture():
            destination = site.build(self.root, self.archive)
        self.assertEqual(old.read_bytes(), b"unchanged legacy binary")
        self.assertEqual(set(p.name for p in destination.iterdir()), {site.ARCHIVE_NAME, "index.html", "SHA256SUMS.txt", "manifest.json"})
        self.assertEqual((destination / site.ARCHIVE_NAME).read_bytes(), self.archive)
        manifest = json.loads((destination / "manifest.json").read_bytes())
        self.assertFalse(manifest["commercial_ready"])
        self.assertFalse(manifest["server_deployment_sent"])
        self.assertEqual(manifest["source_commit"], site.SOURCE_COMMIT)
        self.assertIn('/downloads/', (destination / "index.html").read_text())
        for row in (destination / "SHA256SUMS.txt").read_text().splitlines():
            digest, name = row.split("  ", 1)
            self.assertEqual(site.sha256((destination / name).read_bytes()), digest)

    def test_existing_destination_is_not_overwritten(self):
        destination = self.root / "downloads" / "source-panel"
        destination.mkdir(parents=True)
        sentinel = destination / "index.html"
        sentinel.write_text("existing site")
        with self.pinned_fixture(), self.assertRaisesRegex(site.SiteBundleError, "destination_already_exists"):
            site.build(self.root, self.archive)
        self.assertEqual(sentinel.read_text(), "existing site")

    def test_symlink_download_directory_cannot_redirect_writes(self):
        outside = self.root / "outside"
        outside.mkdir()
        output = self.root / "output"
        output.mkdir()
        (output / "downloads").symlink_to(outside, target_is_directory=True)
        with self.pinned_fixture(), self.assertRaisesRegex(site.SiteBundleError, "output_symlink_forbidden"):
            site.build(output, self.archive)
        self.assertEqual(list(outside.iterdir()), [])

    def test_symlink_output_ancestor_is_rejected(self):
        actual = self.root / "actual"
        actual.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(actual, target_is_directory=True)
        with self.pinned_fixture(), self.assertRaisesRegex(site.SiteBundleError, "output_symlink_forbidden"):
            site.build(alias, self.archive)
        self.assertEqual(list(actual.iterdir()), [])

    def test_matching_fixture_checksum_does_not_allow_unexpected_archive_paths(self):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("../outside", b"unsafe")
        data = stream.getvalue()
        with self.pinned_fixture(data), self.assertRaisesRegex(site.SiteBundleError, "archive_member_set_mismatch"):
            site.build(self.root, data)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_local_archive_mode_never_contacts_the_network(self):
        source = self.root / "source.zip"
        source.write_bytes(self.archive)
        with self.pinned_fixture(), mock.patch.object(site.urllib.request, "urlopen") as network:
            self.assertEqual(site.read_archive(source), self.archive)
        network.assert_not_called()


if __name__ == "__main__":
    unittest.main()
