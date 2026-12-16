import contextlib,io,json,pathlib,tempfile,unittest
from unittest.mock import patch
import vps_output_recovery_upgrade as subject

SOURCE='ea36e41bf7b7834b11d9963e37c0f968b48492221d5009c2660bb7d393ae82e8'
ORIGIN='https://kanus-go-'+SOURCE[:10]+'---us-commerce-iqhblf63dq-ez.a.run.app'
def ready():
    return dict(protocol='kanus-go-managed-v1',role='commerce',source_sha256=SOURCE,daily_runtime_enforced=False,max_uptime=3600,idle=600,
                **{k:True for k in ('runtime_profile_verified','ready','adapter_available','policy_matches','watchdog_fresh','quiescent','output_recovery_enabled','output_recovery_adapter_verified')})

class RecoveryUpgradeTests(unittest.TestCase):
    def setUp(self):
        u=subject.upgrade;keys=('ROOT','APP','UNIT','SERVICE','OLD_ORIGIN','OLD_BINARY','OLD_SHA','OLD_SERVICE','OLD_PORT','PORT')
        original={k:getattr(u,k) for k in keys};self.addCleanup(lambda:[setattr(u,k,v) for k,v in original.items()]);subject.configure()
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);u.ROOT=pathlib.Path(self.temp.name)
        (u.ROOT/'config-vps-manifest.json').write_text(json.dumps({'cloud_source_sha256':SOURCE}))

    def execute(self,small='PASS',large='PASS',statuses=None,retest_small=True):
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(subject,'require_terminal'));stack.enter_context(patch.object(subject,'existing_connection_guard'))
            stack.enter_context(patch.object(subject,'get',side_effect=statuses,return_value=(200,{},json.dumps(ready()).encode())))
            owner=stack.enter_context(patch.object(subject,'owner_credential',return_value='PUBLIC_TEST_VECTOR'))
            results=[{'candidate_small_output':small},{'bounded_output_recovery':large}] if retest_small else [{'bounded_output_recovery':large}]
            probe=stack.enter_context(patch.object(subject,'probe',side_effect=results))
            install=stack.enter_context(patch.object(subject.upgrade,'install'));stack.enter_context(patch.object(subject.time,'sleep'));stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            error=None
            try:subject.install(ORIGIN,retest_small=retest_small)
            except subject.Guard as failure:error=str(failure)
            return error,install.call_count,probe.call_count,owner.call_count

    def test_large_fail_or_partial_never_changes_public_route(self):
        for status in ('FAIL','PARTIAL','NOT TESTED'):
            self.assertEqual(self.execute(large=status),('recovery_bounded_failed_public_route_unchanged',0,2,1))

    def test_small_fail_prevents_large_request_and_public_route_change(self):
        self.assertEqual(self.execute(small='FAIL'),('recovery_small_failed_public_route_unchanged',0,1,1))

    def test_success_switches_only_after_candidate_lease_is_quiescent(self):
        busy=ready();busy['quiescent']=False
        statuses=[(200,{},json.dumps(value).encode()) for value in (ready(),busy,ready())]
        self.assertEqual(self.execute(statuses=statuses),(None,1,2,1))

    def test_wrong_source_runtime_adapter_or_native_flag_cannot_be_a_ready_recovery_candidate(self):
        self.assertTrue(subject.recovery_ready(ready(),SOURCE))
        for key,value in [('source_sha256','wrong'),('native_output_policy_enabled',True),('output_recovery_adapter_verified',False),('max_uptime',1800),('idle',0),('watchdog_fresh',False)]:
            v=ready();v[key]=value;self.assertFalse(subject.recovery_ready(v,SOURCE))

    def test_long_window_requires_verified_policy_before_credentials_or_calls(self):
        manifest=subject.upgrade.ROOT/'config-vps-manifest.json'
        manifest.write_text(json.dumps({'cloud_source_sha256':SOURCE,'request_window_seconds':1200}))
        self.assertEqual(self.execute(),('recovery_candidate_not_verified_or_busy',0,0,0))
        v=ready();v.update(request_window_seconds=1200,request_window_verified=True)
        self.assertTrue(subject.recovery_ready(v,SOURCE,True))
        for key,value in [('request_window_seconds',600),('request_window_verified',False)]:
            invalid=dict(v);invalid[key]=value
            self.assertFalse(subject.recovery_ready(invalid,SOURCE,True))

    def test_no_start_cap_manifest_requires_verified_disabled_policy_before_model_request(self):
        manifest=subject.upgrade.ROOT/'config-vps-manifest.json'
        manifest.write_text(json.dumps({'cloud_source_sha256':SOURCE,'daily_starts_enforced':False}))
        self.assertEqual(self.execute(),('recovery_candidate_not_verified_or_busy',0,0,0))
        v=ready();v['daily_starts_enforced']=False
        self.assertTrue(subject.recovery_ready(v,SOURCE,False,True))
        v['daily_starts_enforced']=True
        self.assertFalse(subject.recovery_ready(v,SOURCE,False,True))

    def test_provider_guard_manifest_refuses_old_candidate_before_model_request(self):
        manifest=subject.upgrade.ROOT/'config-vps-manifest.json'
        manifest.write_text(json.dumps({'cloud_source_sha256':SOURCE,'provider_start_guard':True}))
        self.assertEqual(self.execute(),('recovery_candidate_not_verified_or_busy',0,0,0))
        v=ready();v['provider_start_guard_verified']=True
        self.assertTrue(subject.recovery_ready(v,SOURCE,False,False,True))

    def test_provider_metadata_failure_prevents_any_model_request(self):
        manifest=subject.upgrade.ROOT/'config-vps-manifest.json'
        manifest.write_text(json.dumps({'cloud_source_sha256':SOURCE,'provider_start_guard':True}))
        current=ready();current['provider_start_guard_verified']=True
        statuses=[(200,{},json.dumps(current).encode()),(503,{},json.dumps({'reason':'provider_operation_read_failed'}).encode())]
        self.assertEqual(self.execute(statuses=statuses,retest_small=False),('provider_start_status_read_not_verified_no_model_request',0,0,1))
    def test_verified_read_only_start_snapshot_precedes_model_acceptance(self):
        manifest=subject.upgrade.ROOT/'config-vps-manifest.json'
        manifest.write_text(json.dumps({'cloud_source_sha256':SOURCE,'provider_start_guard':True}))
        current=ready();current['provider_start_guard_verified']=True
        snapshot={'read_verified':True,'state':'none','state_write_sent':False,'provider_action_sent':False}
        statuses=[(200,{},json.dumps(v).encode()) for v in (current,snapshot,current)]
        self.assertEqual(self.execute(statuses=statuses,retest_small=False),(None,1,1,1))

    def test_busy_candidate_is_rejected_before_credentials_or_model_calls(self):
        v=ready();v['quiescent']=False
        self.assertEqual(self.execute(statuses=[(200,{},json.dumps(v).encode())]),('recovery_candidate_not_verified_or_busy',0,0,0))

    def test_new_service_stays_loopback_and_old_binary_and_service_are_pinned(self):
        u=subject.upgrade;self.assertEqual((u.OLD_PORT,u.PORT),(8794,8795))
        self.assertEqual(u.OLD_SERVICE,'kanus-model-output.service')
        self.assertEqual(u.OLD_SHA,'e37750a434dd3515f14673394e00ee463a3766c262c7d00b846d46b6dd8c6a4e')
        self.assertIn(b'--listen=127.0.0.1:8795',u.new_unit(u.APP/'kanus-model-pipeline',ORIGIN))

    def test_acceptance_only_mode_skips_redundant_small_call_but_still_tests_full_recovery(self):
        self.assertEqual(self.execute(retest_small=False),(None,1,1,1))

    def test_acceptance_only_mode_never_skips_failed_or_partial_recovery(self):
        for value in ('FAIL','PARTIAL','NOT TESTED'):
            self.assertEqual(self.execute(large=value,retest_small=False),('recovery_bounded_failed_public_route_unchanged',0,1,1))

    def test_selected_rows_are_restored_after_failure_and_are_not_runtime_policy_changes(self):
        previous=subject.acceptance.BOUNDED_ROWS
        def inspect(origin,retest_small):
            self.assertEqual(subject.acceptance.BOUNDED_ROWS,400)
            raise subject.Guard('fixture_rejected')
        with patch.object(subject,'install_selected',side_effect=inspect):
            with self.assertRaisesRegex(subject.Guard,'fixture_rejected'):subject.install(ORIGIN,False,rows=400)
        self.assertEqual(subject.acceptance.BOUNDED_ROWS,previous)

    def test_invalid_row_configuration_never_reaches_credentials_or_live_model(self):
        with patch.object(subject,'install_selected') as install:
            for value in (True,0,999,'400'):
                with self.assertRaisesRegex(subject.Guard,'acceptance_rows_invalid'):subject.install(ORIGIN,False,rows=value)
            install.assert_not_called()

if __name__=='__main__':unittest.main()
