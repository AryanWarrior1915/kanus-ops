import contextlib,io,json,pathlib,tempfile,unittest
from unittest.mock import patch
import vps_native_output_upgrade as subject

SOURCE='bab5bcdd573ea34896f0e1157f72dd6fa3ebcafa057e69cfc221809f8253d8b9'
ORIGIN='https://kanus-go-'+SOURCE[:10]+'---us-commerce-iqhblf63dq-ez.a.run.app'

def ready():
    return dict(protocol='kanus-go-managed-v1',role='commerce',source_sha256=SOURCE,
                daily_runtime_enforced=False,max_uptime=3600,idle=600,
                **{k:True for k in ('runtime_profile_verified','ready','adapter_available',
                    'policy_matches','watchdog_fresh','quiescent','native_output_policy_enabled','native_adapter_verified')})

class NativeUpgradeTests(unittest.TestCase):
    def setUp(self):
        u=subject.upgrade
        original={k:getattr(u,k) for k in ('ROOT','APP','UNIT','SERVICE','OLD_ORIGIN','OLD_BINARY','OLD_SHA','OLD_SERVICE','OLD_PORT','PORT')}
        self.addCleanup(lambda:[setattr(u,k,v) for k,v in original.items()])
        subject.configure()
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        u.ROOT=pathlib.Path(self.temp.name)
        (u.ROOT/'config-vps-manifest.json').write_text(json.dumps({'cloud_source_sha256':SOURCE}))

    def test_native_gate_requires_source_runtime_fresh_quiescence_and_adapter(self):
        self.assertTrue(subject.native_ready(ready(),SOURCE))
        for key,value in [('native_adapter_verified',False),('native_output_policy_enabled',False),
                          ('quiescent',False),('watchdog_fresh',False),('source_sha256','wrong'),
                          ('daily_runtime_enforced',True),('max_uptime',1800),('idle',0)]:
            r=ready();r[key]=value
            self.assertFalse(subject.native_ready(r,SOURCE),key)

    def run_install(self,preflight='PASS',statuses=None,large='PASS'):
        with contextlib.ExitStack() as stack:
            terminal=stack.enter_context(patch.object(subject,'require_terminal'))
            guard=stack.enter_context(patch.object(subject,'existing_connection_guard'))
            getter=stack.enter_context(patch.object(subject,'get',side_effect=statuses,return_value=(200,{},json.dumps(ready()).encode())))
            owner=stack.enter_context(patch.object(subject,'owner_credential',return_value='PUBLIC_TEST_VECTOR'))
            probe=stack.enter_context(patch.object(subject,'probe',side_effect=[{'native_preflight':preflight},{'large_output_acceptance':large}]))
            install=stack.enter_context(patch.object(subject.upgrade,'install'))
            stack.enter_context(patch.object(subject.time,'sleep'))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            try:subject.install(ORIGIN)
            except subject.Guard as error:return str(error),install.call_count,probe.call_count,owner.call_count
            return None,install.call_count,probe.call_count,owner.call_count

    def test_failed_or_partial_preflight_never_changes_public_connection(self):
        for value in ('FAIL','PARTIAL','NOT TESTED'):
            error,installs,probes,owners=self.run_install(value)
            self.assertEqual(error,'native_preflight_failed_public_route_unchanged')
            self.assertEqual((installs,probes,owners),(0,1,1))

    def test_unready_candidate_is_rejected_before_credential_or_generation(self):
        r=ready();r['native_adapter_verified']=False
        result=self.run_install(statuses=[(200,{},json.dumps(r).encode())])
        self.assertEqual(result,('native_candidate_not_verified_or_busy',0,0,0))

    def test_large_partial_or_fail_keeps_old_public_route_after_small_success(self):
        for value in ('FAIL','PARTIAL','NOT TESTED'):
            self.assertEqual(self.run_install(large=value),('native_large_output_failed_public_route_unchanged',0,2,1))

    def test_success_changes_connection_only_after_preflight_releases_lease(self):
        busy=ready();busy['quiescent']=False
        statuses=[(200,{},json.dumps(r).encode()) for r in (ready(),busy,ready())]
        self.assertEqual(self.run_install(statuses=statuses),(None,1,2,1))

    def test_busy_preflight_never_switches_public_route(self):
        busy=ready();busy['quiescent']=False
        statuses=[(200,{},json.dumps(r).encode()) for r in [ready()]+[busy]*30]
        result=self.run_install(statuses=statuses)
        self.assertEqual(result,('native_preflight_not_quiescent_public_route_unchanged',0,2,1))

    def test_terminal_guard_runs_before_existing_artifacts_credentials_or_generation(self):
        with (patch.object(subject,'require_terminal',side_effect=subject.Guard('terminal')),
             patch.object(subject,'existing_connection_guard') as artifacts,
             patch.object(subject,'owner_credential') as owner,
             patch.object(subject,'probe') as probe):
            with self.assertRaisesRegex(subject.Guard,'terminal'):subject.install(ORIGIN)
            artifacts.assert_not_called();owner.assert_not_called();probe.assert_not_called()

    def test_native_service_remains_loopback_and_pins_live_old_transport(self):
        u=subject.upgrade
        self.assertEqual((u.OLD_PORT,u.PORT),(8794,8795))
        self.assertEqual(u.OLD_SERVICE,'kanus-model-output.service')
        self.assertEqual(u.OLD_SHA,'e37750a434dd3515f14673394e00ee463a3766c262c7d00b846d46b6dd8c6a4e')
        unit=u.new_unit(u.APP/'kanus-model-pipeline',ORIGIN)
        self.assertIn(b'--listen=127.0.0.1:8795',unit)
        self.assertNotIn(b'0.0.0.0',unit)

    def test_failed_public_check_restores_route_and_stops_only_new_service(self):
        p=subject.upgrade.ROOT/'routes.conf';p.write_bytes(b'old')
        def fail():raise subject.Guard('public_failure')
        with patch.object(subject.upgrade,'command',return_value='') as command,contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(subject.Guard):
                subject.upgrade.route_transaction({p:(b'old',b'new')},lambda:None,lambda:None,fail,lambda:None)
        self.assertEqual(p.read_bytes(),b'old')
        stops=[c.args[0] for c in command.call_args_list if 'disable' in c.args[0]]
        self.assertEqual(stops,[['systemctl','disable','--now','kanus-model-native-output.service']])

if __name__=='__main__':unittest.main()
