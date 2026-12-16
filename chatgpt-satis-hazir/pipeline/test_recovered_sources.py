import json, pathlib, shutil, tempfile, unittest
import verify_recovered_sources as source

class SourceIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)/'pipeline'
        shutil.copytree(source.ROOT, self.root, ignore=shutil.ignore_patterns(
            '__pycache__', source.BINARY, '.transport-*'))

    def test_source_verification_does_not_claim_missing_binary_or_desktop_source(self):
        result = source.verify(self.root)
        self.assertEqual(result['transport_artifact'], 'NOT_MATERIALIZED')
        self.assertFalse(result['full_desktop_source_recovered'])
        self.assertFalse(result['live_deployment_sent'])

    def test_modified_cloud_code_cannot_retain_the_published_identity(self):
        path = self.root/'cloud/gce_start_guard.py'; path.write_bytes(path.read_bytes()+b'\n# changed\n')
        with self.assertRaisesRegex(ValueError, 'cloud file digest mismatch'):
            source.verify(self.root)

    def test_relabelled_snapshot_is_not_accepted(self):
        path = self.root/'bundle-manifest.json'; value=json.loads(path.read_bytes())
        value['source_sha256']='0'*64;path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'source identity mismatch'):
            source.verify(self.root)

    def test_changed_vps_policy_is_not_accepted(self):
        path = self.root/'config-vps-manifest.json';value=json.loads(path.read_bytes())
        value['daily_starts_enforced']=True;path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'VPS file digest mismatch'):
            source.verify(self.root)

    def test_wrong_transport_binary_is_not_accepted(self):
        (self.root/source.BINARY).write_bytes(b'not-the-published-binary')
        with self.assertRaisesRegex(ValueError, 'VPS file digest mismatch'):
            source.verify(self.root)

    def test_manifest_cannot_read_outside_the_snapshot(self):
        path = self.root/'bundle-manifest.json';value=json.loads(path.read_bytes())
        value['files']={'../outside':'0'*64};path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'unsafe snapshot path'):
            source.verify(self.root)

if __name__ == '__main__':
    unittest.main()
