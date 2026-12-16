import contextlib, io, json, pathlib, tempfile, unittest
from unittest.mock import patch
import panel_project_smoke as subject

KEY = "us1.e30.invalid"


class ProjectSmokeTests(unittest.TestCase):
    def test_failure_summary_exposes_only_known_reason_codes_not_model_or_credential_content(
        self,
    ):
        with tempfile.TemporaryDirectory() as folder:
            root = self.project(folder, status="failed")
            (root / ".us-tasks/task.json").write_text(
                json.dumps(
                    {
                        "Status": "failed",
                        "Note": "unknown field PUBLIC_UNTRUSTED_FIXTURE " + KEY,
                    }
                )
            )
            summary = subject.failure_summary(root)
            self.assertEqual(summary["tasks"][0]["reason_codes"], ["unknown_field"])
            self.assertNotIn(KEY, json.dumps(summary))
            self.assertNotIn("PUBLIC_UNTRUSTED_FIXTURE", json.dumps(summary))

    def project(self, folder, status="completed"):
        root = pathlib.Path(folder)
        (root / "calculator.py").write_text("def add(a, b):\n    return a + b\n")
        (root / "README.md").write_text("KANUS_GPU_PROJECT_OK")
        (root / ".us-tasks").mkdir()
        (root / ".us-tasks/task.json").write_text(json.dumps({"Status": status}))
        return root

    def test_restricted_generated_function_is_executed_on_four_independent_inputs(self):
        self.assertEqual(
            subject.check_generated_function("def add(a,b):\n return a+b\n"), 4
        )

    def test_unsafe_generated_programs_are_rejected_before_execution(self):
        samples = [
            "import os\ndef add(a,b): return a+b",
            "print('unsafe')",
            "def add(a,b): return a-b",
            "def add(a,b): return a.__class__",
            "@print\ndef add(a,b): return a+b",
            "def add(a,b=print('unsafe')): return a+b",
        ]
        for sample in samples:
            with patch("builtins.exec") as execute:
                with self.assertRaises(subject.Guard):
                    subject.check_generated_function(sample)
                execute.assert_not_called()

    def test_completed_project_requires_both_generated_files_and_completed_panel_record(
        self,
    ):
        with tempfile.TemporaryDirectory() as folder:
            proof = subject.verify_project(self.project(folder), KEY)
            self.assertEqual(set(proof["files_sha256"]), {"calculator.py", "README.md"})
            self.assertEqual(proof["semantic_test_cases"], 4)

    def test_incomplete_task_cannot_pass_even_with_correct_files(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(subject.Guard, "panel_task_not_completed"):
                subject.verify_project(self.project(folder, status="failed"), KEY)

    def test_missing_file_and_symlink_cannot_pass(self):
        for mode in ("missing", "symlink"):
            with tempfile.TemporaryDirectory() as folder:
                root = self.project(folder)
                (root / "calculator.py").unlink()
                if mode == "symlink":
                    (root / "calculator.py").symlink_to(root / "README.md")
                with self.assertRaises(subject.Guard):
                    subject.verify_project(root, KEY)

    def test_credential_persistence_is_reported_without_credential_content(self):
        with tempfile.TemporaryDirectory() as folder:
            root = self.project(folder)
            (root / ".us-tasks/task.json").write_text(
                json.dumps({"Status": "completed", "bad_fixture": KEY})
            )
            with self.assertRaises(subject.Guard) as error:
                subject.verify_project(root, KEY)
            self.assertNotIn(KEY, str(error.exception))

    def test_package_hash_mismatch_never_writes_or_runs_the_download(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
            subject.OPENER, "open", return_value=io.BytesIO(b"bad fixture")
        ):
            destination = pathlib.Path(folder) / "US"
            with self.assertRaisesRegex(subject.Guard, "package_hash_mismatch"):
                subject.download_panel(destination)
            self.assertFalse(destination.exists())

    def test_nonroot_call_never_fetches_license_or_starts_a_process(self):
        with patch.object(subject.os, "geteuid", return_value=1000), patch.object(
            subject, "owner_credential"
        ) as credential, patch.object(subject.subprocess, "Popen") as process:
            with self.assertRaisesRegex(subject.Guard, "interactive_linux"):
                subject.run()
            credential.assert_not_called()
            process.assert_not_called()


if __name__ == "__main__":
    unittest.main()
