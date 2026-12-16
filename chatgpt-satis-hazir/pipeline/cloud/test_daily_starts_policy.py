import dataclasses,json,pathlib,sys,types,unittest
from unittest.mock import patch
import apply_daily_starts_policy as subject
import apply_daily_runtime_policy as daily
import apply_runtime_profile as runtime
import apply_request_window as window
import kanus_go_bridge as bridge
import test_controller_integration as fixture
from test_bridge import TARGET,KEY,Response

class DailyStartsPolicyTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ControllerIntegration();self.f.setUp();self.addCleanup(self.f.doCleanups)
        source=(pathlib.Path(__file__).parent/'reference/inference_lifecycle.py').read_text()
        self.source=window.patch_request_window_source(runtime.patch_runtime_source(daily.patch_source(source)))
        self.module=types.ModuleType('kanus_no_start_cap_fixture');sys.modules[self.module.__name__]=self.module
        self.addCleanup(sys.modules.pop,self.module.__name__,None)
        exec(compile(subject.patch_daily_starts_source(self.source),'<start-policy-fixture>','exec'),self.module.__dict__)
        f=self.f;f.policy=self.module.WorkerPolicy(**dataclasses.asdict(f.policy))
        f.controller=self.module.LifecycleController(f.store,f.provider,[f.policy],lambda value:True,clock=lambda:f.now[0],sleeper=lambda n:f.now.__setitem__(0,f.now[0]+n))
        client=fixture.managed.ManagedModelClient(f.controller,{'a100':lambda body:Response()})
        f.app=bridge.GoOwnerBridge(lambda e,s:[],dict(TARGET,daily_runtime_enforced=False,runtime_profile='60-10',request_window_seconds=1200,output_recovery=True,daily_starts_enforced=False),client=client,verify=lambda value:value==KEY)
        f.store.change('a100',lambda s:s.update(day=0,starts=6,day_seconds=3779,billed_at=f.now[0],provider_status='TERMINATED'))

    def test_seventh_start_succeeds_and_keeps_both_counters_and_all_other_limits(self):
        f=self.f
        with patch.object(bridge,'verified_transport',return_value=object()):status,data=f.call()
        self.assertEqual(status,'200 OK');self.assertIn(b'[DONE]',data)
        state=f.store.view('a100');self.assertEqual(state['starts'],7)
        self.assertGreaterEqual(state['day_seconds'],3779);self.assertEqual(f.provider.starts,1)
        self.assertEqual((f.policy.max_uptime_seconds,f.policy.idle_seconds,f.policy.request_seconds,f.policy.lease_seconds,f.policy.capacity,f.policy.daily_starts),(3600,600,1200,60,10,6))
        self.assertFalse(f.app.daily_starts_enforced(f.policy));self.assertEqual(state['leases'],{})

    def test_unknown_or_twice_patched_controller_is_refused(self):
        for source in (self.source.replace('daily start budget exhausted','changed'),subject.patch_daily_starts_source(self.source)):
            with self.assertRaises(daily.PolicyPatchError):subject.patch_daily_starts_source(source)

    def test_other_worker_still_rejects_seventh_start(self):
        f=self.f;fields=dataclasses.asdict(f.policy);fields.update(instance_id='123456',request_seconds=600,max_uptime_seconds=1800)
        other=self.module.WorkerPolicy(**fields)
        controller=self.module.LifecycleController(f.store,f.provider,[other],lambda _:True,clock=lambda:f.now[0])
        f.store.change(other.key,lambda s:s.update(leases={'public':{'expires':f.now[0]+60,'deadline':f.now[0]+600}}))
        with self.assertRaisesRegex(self.module.LifecycleError,'daily start budget exhausted'):controller._claim(other,'start')
        self.assertEqual(f.provider.starts,0);self.assertEqual(f.store.view(other.key)['starts'],6)

    def test_readiness_requires_real_code_marker_for_commerce_and_watchdog(self):
        f=self.f
        with patch.object(bridge,'verified_transport',return_value=object()):
            self.assertFalse(f.app.readiness()['daily_starts_enforced'])
            self.assertTrue(f.app.readiness()['ready'])
        watchdog=bridge.GoOwnerBridge(lambda e,s:[],dict(TARGET,role='watchdog',runtime_profile='60-10',daily_runtime_enforced=False,daily_starts_enforced=False),client=f.controller)
        with patch.dict(bridge.os.environ,{'US_ALLOW_DISCARD_LOCAL_SSD':'1'}):
            self.assertTrue(watchdog.readiness()['ready']);self.assertFalse(watchdog.readiness()['daily_starts_enforced'])
        self.module.KANUS_DAILY_STARTS_DISABLED_FOR=None
        self.assertFalse(f.app.readiness()['ready']);self.assertFalse(watchdog.readiness()['ready'])

    def test_resource_projection_reports_no_cap_without_writing_counters(self):
        f=self.f;before=f.store.view('a100')
        value=bridge.resource_snapshot(f.policy,before,f.now[0],True,False,False)
        self.assertEqual(value['stored_daily_starts'],6)
        self.assertFalse(value['limits']['daily_starts_enforced']);self.assertIsNone(value['limits']['effective_daily_starts_limit'])
        self.assertNotIn('daily_starts_exhausted',value['reference_block_reasons'])
        self.assertEqual(f.store.view('a100'),before)
        self.assertIn('daily_starts_exhausted',bridge.resource_snapshot(f.policy,before,f.now[0],True,False,True)['reference_block_reasons'])

    def test_watchdog_stale_capacity_and_session_guard_still_fail_closed(self):
        f=self.f;f.now[0]=3000;f.store.watchdog_beat(f.now[0])
        for change,reason in [({'leases':{str(i):{'expires':f.now[0]+60,'deadline':f.now[0]+1200} for i in range(10)}},'queue is full'),({'run_since':1,'leases':{}},'uptime limit')]:
            f.store.change('a100',lambda s:s.update(change))
            with self.assertRaisesRegex(self.module.LifecycleError,reason):f.controller.acquire('public',f.policy.model)
        f.now[0]+=121
        with self.assertRaisesRegex(self.module.LifecycleError,'watchdog'):f.controller.acquire('public',f.policy.model)
        self.assertEqual(f.provider.starts,0)

if __name__=='__main__':unittest.main()
