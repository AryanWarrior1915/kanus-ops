import json,pathlib,tempfile,unittest
import panel_native_project_smoke as subject

class NativeProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name)
        (self.root/'calculator.py').write_text('def add(a, b):\n    return a + b\n')
        (self.root/'README.md').write_text(subject.MARKER)
        (self.root/'records.json').write_text(json.dumps({'marker':subject.LARGE_MARKER,
            'rows':[{'n':n,'text':subject.ROW_TEXT} for n in range(1,subject.ROWS+1)]}))
        (self.root/'.us-tasks').mkdir()
        (self.root/'.us-tasks'/'task.json').write_text(json.dumps({'Status':'completed'}))

    def verify(self):return subject.verify_project(self.root,'PUBLIC_TEST_VECTOR')

    def test_exact_completed_three_file_project_runs_four_restricted_semantic_cases(self):
        result=self.verify()
        self.assertEqual(result['semantic_test_cases'],4)
        self.assertEqual(result['dataset_rows_verified'],100)
        self.assertEqual(set(result['files_sha256']),{'calculator.py','README.md','records.json'})

    def test_missing_dataset_or_duplicate_rows_cannot_pass(self):
        path=self.root/'records.json';original=path.read_bytes();path.unlink()
        with self.assertRaises(subject.smoke.Guard):self.verify()
        path.write_bytes(original);value=json.loads(original);value['rows'][-1]=value['rows'][0]
        path.write_text(json.dumps(value))
        with self.assertRaisesRegex(subject.smoke.Guard,'dataset'):self.verify()

    def test_extra_file_symlink_and_persisted_credential_are_rejected(self):
        p=self.root/'extra.txt';p.write_text('public fixture')
        with self.assertRaisesRegex(subject.smoke.Guard,'unexpected'):self.verify()
        p.unlink();p.symlink_to(self.root/'README.md')
        with self.assertRaisesRegex(subject.smoke.Guard,'symlink'):self.verify()
        p.unlink();(self.root/'README.md').write_text(subject.MARKER+' PUBLIC_TEST_VECTOR')
        with self.assertRaisesRegex(subject.smoke.Guard,'credential_persistence'):self.verify()

    def test_failed_task_is_not_accepted_even_when_all_project_files_exist(self):
        (self.root/'.us-tasks'/'task.json').write_text(json.dumps({'Status':'failed'}))
        with self.assertRaisesRegex(subject.smoke.Guard,'task_not_completed'):self.verify()

    def test_generated_import_or_call_never_executes(self):
        (self.root/'calculator.py').write_text('import os\nos.system("false")\ndef add(a,b): return a+b\n')
        with self.assertRaisesRegex(subject.smoke.Guard,'outside_exact_safe_ast'):self.verify()

if __name__=='__main__':unittest.main()
