import pathlib,tempfile,unittest
from unittest.mock import patch
import vps_provider_context_upgrade as subject
from vps_install import unit_bytes

class ProviderUpgradeTests(unittest.TestCase):
    def setUp(self):
        keys=['APP','UNIT','SERVICE','OLD_ORIGIN','OLD_BINARY','OLD_SHA','OLD_SERVICE','OLD_PORT','PORT']
        original={k:getattr(subject.upgrade,k) for k in keys}
        self.addCleanup(lambda:[setattr(subject.upgrade,k,v) for k,v in original.items()])
        subject.configure()

    def test_new_transport_is_private_and_old_unit_is_exact_known_runtime_unit(self):
        u=subject.upgrade
        new=u.new_unit(u.APP/'kanus-model-pipeline','https://fixture.run.app')
        self.assertIn(b'--listen=127.0.0.1:8794',new)
        self.assertIn(b'User=uslic',new)
        self.assertNotIn(b'0.0.0.0',new)
        self.assertEqual(u.OLD_PORT,8793)
        self.assertEqual(u.OLD_SERVICE,'kanus-model-config.service')
        self.assertEqual(u.OLD_SHA,'e37750a434dd3515f14673394e00ee463a3766c262c7d00b846d46b6dd8c6a4e')

    def test_rollback_stops_only_new_service_and_preserves_previous_services(self):
        u=subject.upgrade
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'route.conf';path.write_bytes(b'old')
            def fail():raise u.Guard('fixture')
            with patch.object(u,'command',return_value='') as command:
                with self.assertRaises(u.Guard):u.route_transaction({path:(b'old',b'new')},lambda:None,lambda:None,fail,lambda:None)
            self.assertEqual(path.read_bytes(),b'old')
            calls=[c.args[0] for c in command.call_args_list]
            self.assertIn(['systemctl','disable','--now','kanus-model-output.service'],calls)
            self.assertFalse(any('kanus-model-config.service' in c or 'us-license-hook-test.service' in c for c in calls))

    def test_operator_interrupt_after_route_write_restores_previous_route(self):
        u=subject.upgrade
        with tempfile.TemporaryDirectory() as folder:
            path=pathlib.Path(folder)/'route.conf';path.write_bytes(b'old')
            def interrupt():raise KeyboardInterrupt()
            with patch.object(u,'command',return_value='') as command:
                with self.assertRaises(u.Guard):u.route_transaction({path:(b'old',b'new')},lambda:None,lambda:None,interrupt,lambda:None)
            self.assertEqual(path.read_bytes(),b'old')
            self.assertIn(['systemctl','disable','--now','kanus-model-output.service'],[c.args[0] for c in command.call_args_list])

if __name__=='__main__':unittest.main()
