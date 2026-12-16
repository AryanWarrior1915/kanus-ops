import pathlib,tempfile,unittest
from unittest.mock import patch
import vps_output_runtime_upgrade as subject

class RuntimeVPSUpgradeTests(unittest.TestCase):
    def test_only_verified_sixty_ten_cloud_candidate_is_ready(self):
        value=dict(protocol='kanus-go-managed-v1',role='commerce',source_sha256='fixture',daily_runtime_enforced=False,max_uptime=3600,idle=600,runtime_profile_verified=True,**{k:True for k in ['ready','adapter_available','policy_matches','watchdog_fresh','quiescent']})
        self.assertTrue(subject.policy_ready(value,'fixture'))
        for key,bad in [('max_uptime',1800),('idle',900),('quiescent',False),('runtime_profile_verified',False)]:
            changed=dict(value);changed[key]=bad;self.assertFalse(subject.policy_ready(changed,'fixture'))

    def test_new_unit_remains_uslic_private_loopback_and_same_sandbox(self):
        unit=subject.new_unit(pathlib.Path('/opt/kanus-model-config/kanus-model-pipeline'),'https://fixture.run.app').decode()
        for expected in ['User=uslic','--listen=127.0.0.1:8793','NoNewPrivileges=true','ProtectSystem=strict','ProtectHome=true']:
            self.assertIn(expected,unit)
        self.assertNotIn('0.0.0.0',unit)

    def test_failed_public_check_restores_routes_without_stopping_existing_policy(self):
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'route.conf';path.write_bytes(b'old')
            def fail():raise subject.Guard('fixture')
            with patch.object(subject,'command',return_value='') as command:
                with self.assertRaises(subject.Guard):subject.route_transaction({path:(b'old',b'new')},lambda:None,lambda:None,fail,lambda:None)
                self.assertEqual(path.read_bytes(),b'old')
                calls=[c.args[0] for c in command.call_args_list]
                self.assertIn(['systemctl','disable','--now','kanus-model-config.service'],calls)
                self.assertFalse(any('kanus-model-policy.service' in c or 'us-license-hook-test.service' in c for c in calls))

if __name__=='__main__':unittest.main()
