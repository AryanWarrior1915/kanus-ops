import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import find_original_sources as finder


@unittest.skipUnless(hasattr(os, "O_NOFOLLOW") and os.open in os.supports_dir_fd, "Linux descriptor traversal required")
class SourceFinderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = pathlib.Path(self.temp.name)
        self.root = self.base / "authorized"
        self.root.mkdir()

    def module(self, name, hints=(), module="kiyas"):
        root = self.root / name
        root.mkdir(parents=True)
        (root / "go.mod").write_text('module "' + module + '" // comment\n')
        for hint in hints:
            p = root / hint
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("SOURCE_CONTENT_MUST_NOT_BE_READ")
        return root

    def test_complete_and_partial_hints_rank_without_claiming_a_build(self):
        full = self.module("full", finder.HINTS)
        partial = self.module("partial", finder.HINTS[:2])
        report = finder.find_sources([self.root])
        self.assertEqual([x["path"] for x in report["candidates"]], [str(full), str(partial)])
        self.assertEqual([x["score"] for x in report["candidates"]], [8, 2])
        self.assertTrue(report["scan_complete"])
        self.assertFalse(report["truncated"])
        self.assertEqual(report["build"], "NOT TESTED")
        self.assertFalse(report["commercial_ready"])
        self.assertFalse(report["source_absence_proven"])
        self.assertNotIn("SOURCE_CONTENT", json.dumps(report))

    def test_wrong_module_is_not_a_candidate(self):
        self.module("unrelated", finder.HINTS, module="another")
        report = finder.find_sources([self.root])
        self.assertEqual(report["candidates"], [])
        self.assertEqual(report["counters"]["module_files_read"], 1)
        self.assertTrue(report["scan_complete"])
        self.assertFalse(report["source_absence_proven"])

    def test_source_environment_and_archive_contents_are_never_opened(self):
        root = self.module("project", finder.HINTS)
        (root / ".env").write_text("PRIVATE_ENV_SENTINEL")
        (root / "kanus-source.zip").write_text("PRIVATE_ARCHIVE_SENTINEL")
        original_open = os.open
        files_opened = []

        def tracked_open(path, flags, *args, **kwargs):
            if not flags & os.O_DIRECTORY:
                files_opened.append(str(path))
                self.assertEqual(str(path), "go.mod")
            return original_open(path, flags, *args, **kwargs)

        with mock.patch.object(finder.os, "open", side_effect=tracked_open):
            report = finder.find_sources([self.root])
        self.assertEqual(files_opened, ["go.mod"])
        self.assertEqual(len(report["archives"]), 1)
        self.assertNotIn("SENTINEL", json.dumps(report))
        self.assertNotIn("SOURCE_CONTENT", json.dumps(report))

    def test_root_nested_and_hint_symlinks_are_not_followed(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "go.mod").write_text("module kiyas\n")
        (outside / "model.go").write_text("OUTSIDE_CONTENT")
        alias = self.base / "alias"
        alias.symlink_to(outside, target_is_directory=True)
        blocked = finder.find_sources([alias])
        self.assertFalse(blocked["scan_complete"])
        self.assertEqual(blocked["counters"]["module_files_read"], 0)
        self.assertEqual(blocked["candidates"], [])
        (self.root / "nested_alias").symlink_to(outside, target_is_directory=True)
        project = self.module("inside", finder.HINTS[:2])
        (project / "panelmodel").symlink_to(outside, target_is_directory=True)
        report = finder.find_sources([self.root])
        self.assertEqual(len(report["candidates"]), 1)
        self.assertEqual(report["candidates"][0]["score"], 2)
        self.assertEqual(report["counters"]["symlinks_skipped"], 2)

    def test_entry_depth_and_time_limits_are_explicit(self):
        self.module("nested/project", finder.HINTS)
        entry = finder.find_sources([self.root], max_entries=1)
        self.assertEqual(entry["counters"]["entries"], 1)
        self.assertFalse(entry["scan_complete"])
        self.assertIn("entry_limit", entry["incomplete_reasons"])
        depth = finder.find_sources([self.root], max_depth=0)
        self.assertEqual(depth["candidates"], [])
        self.assertIn("depth_limit", depth["incomplete_reasons"])
        ticks = iter([0, 2])
        timed = finder.find_sources([self.root], max_seconds=1, clock=lambda: next(ticks))
        self.assertEqual(timed["counters"]["entries"], 0)
        self.assertIn("time_limit", timed["incomplete_reasons"])
        self.assertTrue(timed["truncated"])

    def test_project_named_archives_are_metadata_only_and_outputs_are_capped(self):
        for i in range(12):
            self.module("project%02d" % i)
        for i in range(25):
            (self.root / ("kanus-%02d.zip" % i)).write_bytes(b"not an archive")
        for name in ["kiyas.tar", "US-panel.tgz", "KANUS.tar.gz"]:
            (self.root / name).write_bytes(b"metadata only")
        source = self.root / "zz-kanus-source.zip"
        source.write_bytes(b"contents must stay unread")
        (self.root / "unrelated.zip").write_bytes(b"ignore")
        report = finder.find_sources([self.root])
        self.assertEqual(len(report["candidates"]), 10)
        self.assertEqual(len(report["archives"]), 20)
        self.assertEqual(report["counters"]["module_candidates"], 12)
        self.assertEqual(report["counters"]["archives"], 29)
        self.assertEqual(report["archives"][0]["path"], str(source))
        self.assertTrue(report["archives"][0]["source_name_hint"])
        self.assertTrue(report["scan_complete"])
        self.assertTrue(report["output_truncated"])
        self.assertTrue(report["truncated"])
        self.assertTrue(all(set(x) == {"path", "bytes", "source_name_hint"} for x in report["archives"]))

    def test_excluded_descendants_are_pruned(self):
        for name in finder.PRUNE:
            self.module(name + "/project", finder.HINTS)
        report = finder.find_sources([self.root])
        self.assertEqual(report["candidates"], [])
        self.assertEqual(report["counters"]["directories_pruned"], len(finder.PRUNE))
        self.assertEqual(report["counters"]["module_files_read"], 0)
        self.assertTrue(report["scan_complete"])

    def test_large_module_is_not_read_and_partial_scan_is_not_absence(self):
        (self.root / "go.mod").write_bytes(b"module kiyas\n" + b"x" * finder.MOD_LIMIT)
        original_open = os.open

        def no_module_open(path, flags, *args, **kwargs):
            self.assertNotEqual(str(path), "go.mod")
            return original_open(path, flags, *args, **kwargs)

        with mock.patch.object(finder.os, "open", side_effect=no_module_open):
            report = finder.find_sources([self.root])
        self.assertEqual(report["counters"]["module_files_read"], 0)
        self.assertIn("module_size_limit", report["incomplete_reasons"])
        self.assertFalse(report["scan_complete"])
        self.assertFalse(report["source_absence_proven"])

    def test_overlapping_roots_are_not_scanned_twice(self):
        root = self.module("project", finder.HINTS)
        report = finder.find_sources([self.root, root])
        self.assertEqual(len(report["candidates"]), 1)
        self.assertEqual(report["counters"]["module_files_read"], 1)

    def test_cli_requires_explicit_roots_and_invalid_limits_are_rejected(self):
        script = pathlib.Path(finder.__file__)
        p = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("--roots", p.stderr)
        for kwargs in ({"max_seconds": float("inf")}, {"max_entries": 0}, {"max_depth": -1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                finder.find_sources([self.root], **kwargs)


if __name__ == "__main__":
    unittest.main()
