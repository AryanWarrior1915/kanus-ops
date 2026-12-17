import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import check_original_source as source


class OriginalSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = pathlib.Path(self.temp.name)
        self.root = self.base / "original"
        self.root.mkdir()
        (self.root / "go.mod").write_text("module kiyas\n\ngo 1.27.4\n")
        self.inventory, _ = source.load_inventory()
        self.paths = [row["path"] for row in self.inventory["required_files"]]
        self.body = b"package main\n// PRIVATE_SOURCE_BODY_DO_NOT_OUTPUT\n"

    def complete(self):
        for name in self.paths:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.body)

    def test_exact_linux_and_windows_inventory_is_required(self):
        self.assertEqual(len(self.paths), 68)
        self.assertIn("panelmodel/model.go", self.paths)
        self.assertIn("productcatalog/pricing.go", self.paths)
        self.assertIn("rebuilt_license.go", self.paths)
        windows_only = [row["path"] for row in self.inventory["required_files"]
                        if row["platforms"] == ["windows_amd64"]]
        self.assertEqual(len(windows_only), 11)
        self.assertIn("sandbox_legacy.go", windows_only)

    def test_complete_inventory_has_hashes_without_claiming_build_or_commercial_acceptance(self):
        self.complete()
        # Unrelated runtime data must not be discovered or included.
        (self.root / ".env").write_text("DUMMY_VALUE=UNRELATED_PRIVATE_FIXTURE\n")
        report = source.check_source(self.root)
        self.assertTrue(report["source_inventory_complete"])
        self.assertEqual(report["status"], "SOURCE_INVENTORY_COMPLETE")
        self.assertEqual(len(report["present_files"]), 68)
        self.assertEqual({row["sha256"] for row in report["present_files"]},
                         {hashlib.sha256(self.body).hexdigest()})
        self.assertEqual(report["build"], "NOT TESTED")
        self.assertEqual(report["source_provenance"], "NOT VERIFIED")
        self.assertFalse(report["commercial_ready"])
        encoded = json.dumps(report)
        for private in ["PRIVATE_SOURCE_BODY_DO_NOT_OUTPUT", "UNRELATED_PRIVATE_FIXTURE", ".env"]:
            self.assertNotIn(private, encoded)

    def test_module_only_source_reports_all_68_missing_files(self):
        report = source.check_source(self.root)
        self.assertTrue(report["module_verified"])
        self.assertFalse(report["source_inventory_complete"])
        self.assertEqual(report["status"], "SOURCE_INVENTORY_INCOMPLETE")
        self.assertEqual(report["missing_files"], self.paths)
        self.assertEqual(report["present_files"], [])

    def test_windows_only_source_is_required_even_on_linux(self):
        self.complete()
        (self.root / "sandbox_legacy.go").unlink()
        report = source.check_source(self.root)
        self.assertEqual(report["missing_files"], ["sandbox_legacy.go"])
        self.assertFalse(report["source_inventory_complete"])

    def test_wrong_module_and_commented_out_module_are_rejected_before_source_reads(self):
        self.complete()
        for body in ["module example.com/other\n", "// module kiyas\nmodule example.com/other\n",
                     "/* module kiyas */\n", "module kiyas\nmodule example.com/other\n"]:
            with self.subTest(body=body):
                (self.root / "go.mod").write_text(body)
                report = source.check_source(self.root)
                self.assertFalse(report["module_verified"])
                self.assertEqual(report["blocked_files"], [{"path": "go.mod", "code": "module_mismatch"}])
                self.assertEqual(report["present_files"], [])

    def test_quoted_module_and_line_comments_are_recognized(self):
        (self.root / "go.mod").write_text('// supplied module\nmodule "kiyas" // original\n')
        self.assertTrue(source.check_source(self.root)["module_verified"])

    def test_symlink_source_root_or_parent_is_rejected(self):
        alias = self.base / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        for path in [alias, alias / "nested"]:
            with self.subTest(path=path):
                report = source.check_source(path)
                self.assertEqual(report["blocked_files"], [{"path": ".", "code": "symlink_rejected"}])
                self.assertFalse(report["module_verified"])

    def test_source_file_and_nested_directory_symlinks_are_never_hashed(self):
        self.complete()
        outside = self.base / "outside.go"
        outside.write_bytes(b"OUTSIDE_SOURCE_MUST_NOT_BE_READ\n")
        target = self.root / "attachments.go"
        target.unlink()
        target.symlink_to(outside)
        nested = self.root / "panelmodel"
        (nested / "model.go").unlink()
        nested.rmdir()
        nested.symlink_to(self.base, target_is_directory=True)
        report = source.check_source(self.root)
        blocked = {row["path"]: row["code"] for row in report["blocked_files"]}
        self.assertEqual(blocked["attachments.go"], "symlink_rejected")
        self.assertEqual(blocked["panelmodel/model.go"], "symlink_rejected")
        self.assertFalse(report["source_inventory_complete"])
        self.assertNotIn(hashlib.sha256(outside.read_bytes()).hexdigest(), json.dumps(report))

    def test_file_swap_to_symlink_between_stat_and_open_is_rejected(self):
        self.complete()
        outside = self.base / "outside.go"
        outside.write_bytes(b"OUTSIDE_RACE_FIXTURE\n")
        target = self.root / "attachments.go"
        real_open = os.open
        swapped = False

        def racing_open(path, flags, *args, **kwargs):
            nonlocal swapped
            if path == "attachments.go" and not swapped:
                swapped = True
                target.unlink()
                target.symlink_to(outside)
            return real_open(path, flags, *args, **kwargs)

        # Keep the original capability check valid while replacing the callable.
        with mock.patch.object(source.os, "open", side_effect=racing_open) as patched:
            with mock.patch.object(source.os, "supports_dir_fd", os.supports_dir_fd | {patched}):
                report = source.check_source(self.root)
        self.assertTrue(swapped)
        self.assertIn({"path": "attachments.go", "code": "file_unreadable_or_changed"}, report["blocked_files"])
        self.assertFalse(report["source_inventory_complete"])
        self.assertNotIn(hashlib.sha256(outside.read_bytes()).hexdigest(), json.dumps(report))

    def test_file_and_total_read_bounds_block_acceptance(self):
        self.complete()
        target = self.root / "attachments.go"
        target.write_bytes(b"x" * 129)
        with mock.patch.object(source, "MAX_FILE_BYTES", 128):
            report = source.check_source(self.root)
        self.assertIn({"path": "attachments.go", "code": "file_bounds"}, report["blocked_files"])
        target.write_bytes(self.body)
        with mock.patch.object(source, "MAX_TOTAL_BYTES", 64):
            report = source.check_source(self.root)
        self.assertTrue(any(row["code"] == "total_bounds" for row in report["blocked_files"]))
        self.assertFalse(report["source_inventory_complete"])

    def test_cli_requires_explicit_root_and_does_not_choose_experimental_panel(self):
        command = [sys.executable, str(pathlib.Path(source.__file__).resolve())]
        no_root = subprocess.run(command, cwd=self.base, capture_output=True, text=True)
        self.assertEqual(no_root.returncode, 2)
        self.assertIn("--source-root", no_root.stderr)
        result = subprocess.run(command + ["--source-root", str(self.root)],
                                cwd=self.base, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertFalse(json.loads(result.stdout)["source_inventory_complete"])


if __name__ == "__main__":
    unittest.main()
