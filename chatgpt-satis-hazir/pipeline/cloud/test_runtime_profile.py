import dataclasses,pathlib,sys,types,unittest
import apply_daily_runtime_policy as daily
import apply_runtime_profile as runtime
import test_controller_integration as fixture
import kanus_go_bridge as bridge
from test_bridge import TARGET,KEY,Response

class RuntimeProfileTests(unittest.TestCase):
    def setUp(self):
        self.base=fixture.ControllerIntegration();self.base.setUp();self.addCleanup(self.base.doCleanups)
        source=(pathlib.Path(__file__).parent/'reference/inference_lifecycle.py').read_text()
        self.source=source
        self.module=types.ModuleType('kanus_runtime_60_fixture');sys.modules[self.module.__name__]=self.module;self.addCleanup(sys.modules.pop,self.module.__name__,None)
        revised=runtime.patch_runtime_source(daily.patch_source(source))
        exec(compile(revised,'<runtime-profile-fixture>','exec'),self.module.__dict__)
        b=self.base
        b.policy=self.module.WorkerPolicy(**dataclasses.asdict(b.policy))
        b.controller=self.module.LifecycleController(b.store,b.provider,[b.policy],lambda value:True,clock=lambda:b.now[0],sleeper=lambda n:b.now.__setitem__(0,b.now[0]+n))
        client=fixture.managed.ManagedModelClient(b.controller,{'a100':lambda body:Response()})
        b.app=bridge.GoOwnerBridge(lambda e,s:[],dict(TARGET,daily_runtime_enforced=False,runtime_profile='60-10'),client=client,verify=lambda value:value==KEY)

    def test_sixty_minute_profile_is_verified_without_counter_reset(self):
        b=self.base;b.store.change('a100',lambda state:state.update(day=0,day_seconds=3779.11,billed_at=b.now[0]))
        status,data=b.call();self.assertEqual(status,'200 OK');self.assertIn(b'[DONE]',data)
        self.assertGreaterEqual(b.store.view('a100')['day_seconds'],3779.11)
        ready=b.app.readiness();self.assertTrue(ready['ready']);self.assertEqual(ready['max_uptime'],3600);self.assertEqual(ready['idle'],600);self.assertFalse(ready['daily_runtime_enforced']);self.assertTrue(ready['runtime_profile_verified'])

    def test_thirty_minutes_does_not_stop_but_sixty_minutes_does(self):
        b=self.base;b.provider.status='RUNNING'
        for now,expected in [(1802,0),(3602,1)]:
            b.now[0]=now;b.store.watchdog_beat(now)
            b.store.change('a100',lambda s:s.update(phase='ready',provider_status='RUNNING',run_since=1,last_activity=now,billed_at=now,leases={},managed=True,op=None))
            b.controller.reconcile(external=True);self.assertEqual(b.provider.stops,expected)

    def test_idle_still_stops_after_ten_minutes(self):
        b=self.base;b.call();b.now[0]+=601;b.store.watchdog_beat(b.now[0]);b.controller.reconcile(external=True);self.assertEqual(b.provider.stops,1)

    def test_other_instance_keeps_old_uptime_and_daily_guard(self):
        fields=dataclasses.asdict(self.base.policy);fields.update(instance_id='123456',max_uptime_seconds=1800)
        other=self.module.WorkerPolicy(**fields);self.assertEqual(other.max_uptime_seconds,1800);self.assertTrue(self.module._kanus_daily_runtime_enforced(other))

    def test_unknown_validator_is_not_patched(self):
        with self.assertRaises(daily.PolicyPatchError):runtime.patch_runtime_source(self.source.replace('invalid worker identity','changed validator'))

if __name__=='__main__':unittest.main()
