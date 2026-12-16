import dataclasses, hashlib, json, pathlib, sys, types, unittest
from unittest.mock import patch
import apply_daily_runtime_policy as daily
import apply_runtime_profile as runtime
import apply_request_window as window
import kanus_go_bridge as bridge
import test_controller_integration as fixture
from test_bridge import TARGET, KEY

class RequestWindowTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ControllerIntegration();self.f.setUp();self.addCleanup(self.f.doCleanups)
        source=(pathlib.Path(__file__).parent/'reference/inference_lifecycle.py').read_text()
        self.runtime_source=runtime.patch_runtime_source(daily.patch_source(source))
        self.assertEqual(hashlib.sha256(self.runtime_source.encode()).hexdigest(),window.VERIFIED_RUNTIME_SHA256)
        self.module=types.ModuleType('kanus_long_window_fixture');sys.modules[self.module.__name__]=self.module
        self.addCleanup(sys.modules.pop,self.module.__name__,None)
        exec(compile(window.patch_request_window_source(self.runtime_source),'<request-window-fixture>','exec'),self.module.__dict__)
        f=self.f;f.policy=self.module.WorkerPolicy(**dataclasses.asdict(f.policy))
        f.controller=self.module.LifecycleController(f.store,f.provider,[f.policy],lambda value:True,clock=lambda:f.now[0],sleeper=lambda n:f.now.__setitem__(0,f.now[0]+n))
        client=fixture.managed.ManagedModelClient(f.controller,{'a100':lambda body:fixture.Response()})
        f.app=bridge.GoOwnerBridge(lambda e,s:[],dict(TARGET,daily_runtime_enforced=False,runtime_profile='60-10',output_recovery=True,request_window_seconds=1200),client=client,verify=lambda value:value==KEY)

    def test_only_pinned_worker_expands_valid_request_window(self):
        p=self.f.policy
        self.assertEqual((p.request_seconds,p.max_uptime_seconds,p.idle_seconds,p.boot_seconds,p.lease_seconds,p.daily_starts,p.capacity),(1200,3600,600,480,60,6,10))
        other=dataclasses.asdict(p);other.update(instance_id='123456',request_seconds=600,max_uptime_seconds=1800)
        self.assertEqual(self.module.WorkerPolicy(**other).request_seconds,600)
        for invalid in (0,601,1200,True):
            data=dataclasses.asdict(p);data['request_seconds']=invalid
            with self.assertRaises(ValueError):self.module.WorkerPolicy(**data)
        with self.assertRaises(daily.PolicyPatchError):window.patch_request_window_source(self.runtime_source+'\nunknown_overlay=True\n')

    def test_cold_start_rebases_once_heartbeats_never_extend_deadline(self):
        f=self.f;f.store.change('a100',lambda s:s.update(day=0,day_seconds=3779,billed_at=f.now[0]))
        rid=f.app.registry.register(KEY);self.addCleanup(f.app.registry.remove,rid)
        _,lease=f.controller.acquire(rid,f.policy.model)
        # Maintain the boot lease while a fake provider takes 407s to prepare.
        for delay in (30,)*13+(17,):
            f.now[0]+=delay;f.store.watchdog_beat(f.now[0]);f.controller.heartbeat(f.policy,rid)
        ready=f.controller.ensure_ready(f.policy,rid)
        self.assertEqual(ready['deadline'],f.now[0]+1200)
        self.assertEqual(ready['ready_at'],f.now[0])
        deadline=ready['deadline']
        for _ in range(39):
            f.now[0]+=30;f.store.watchdog_beat(f.now[0]);f.controller.heartbeat(f.policy,rid)
            self.assertEqual(f.store.view('a100')['leases'][rid]['deadline'],deadline)
        self.assertGreater(f.now[0]-ready['ready_at'],600)
        self.assertEqual(f.provider.starts,1)
        self.assertGreaterEqual(f.store.view('a100')['day_seconds'],3779)
        f.now[0]=deadline;f.store.watchdog_beat(f.now[0])
        with self.assertRaisesRegex(self.module.LifecycleError,'expired'):f.controller.heartbeat(f.policy,rid)
        f.controller.release(f.policy,rid)
        self.assertEqual(f.store.view('a100')['leases'],{})

    def test_bridge_verifies_code_marker_not_only_claimed_target(self):
        with patch.object(bridge,'verified_transport',return_value=object()):
            ready=self.f.app.readiness()
            self.assertTrue(ready['ready']);self.assertEqual(ready['request_window_seconds'],1200)
            self.assertTrue(ready['request_window_verified'])
            self.module.KANUS_REQUEST_WINDOW_SECONDS=600
            self.assertFalse(self.f.app.readiness()['ready'])

    def test_real_managed_stream_recovers_after_old_600s_boundary_with_one_lease(self):
        import provider_output_recovery as recovery
        from test_provider_output_recovery import Transport, stream, continued_text
        from test_recovery_integration import RecoveryControllerTests
        f=self.f;first='x'*108
        response=stream(first,'length',parts=36)
        read=response.readline
        def timed_read(n=-1):
            f.now[0]+=10;f.store.watchdog_beat(f.now[0])
            # Advance the consumer heartbeat alongside virtual time. In real
            # time ManagedResponse.read1 heartbeats every <=2s during a wait.
            rid=next(iter(f.store.view('a100')['leases']))
            f.controller.heartbeat(f.policy,rid)
            return read(n)
        response.readline=timed_read
        transport=Transport([response,stream(continued_text(first[-96:],' final'))])
        started=f.now[0]
        with patch.object(bridge,'verified_transport',return_value=transport),patch.object(recovery,'verified_transport',return_value=transport),patch.object(f.controller,'acquire',wraps=f.controller.acquire) as acquire:
            status,body=RecoveryControllerTests.invoke(self)
        self.assertEqual(status,'200 OK');self.assertIn(b'[DONE]',body)
        self.assertNotIn(b'event: error',body)
        self.assertGreater(f.now[0]-started,600)
        self.assertLess(f.now[0]-started,1200)
        self.assertEqual(acquire.call_count,1);self.assertEqual(len(transport.calls),2)
        self.assertEqual(f.provider.starts,1);self.assertEqual(f.store.view('a100')['leases'],{})
        self.assertEqual(f.app.registry.entries,{})

class StreamFailureTests(unittest.TestCase):
    def run_failure(self,now=100,deadline=200,valid=True):
        response=types.SimpleNamespace(lease={'created':1,'ready_at':50,'deadline':deadline,'expires':2},controller=types.SimpleNamespace(clock=lambda:now),read1=lambda n:(_ for _ in ()).throw(RuntimeError('PRIVATE_FIXTURE')),close=lambda:None)
        removed=[];registry=types.SimpleNamespace(authorize=lambda rid:valid,remove=removed.append)
        result=b''.join(bridge.LeaseStream(response,registry,'PUBLIC_INVALID_FIXTURE'))
        self.assertEqual(removed,['PUBLIC_INVALID_FIXTURE']);self.assertNotIn(b'[DONE]',result)
        self.assertNotIn(b'PRIVATE_FIXTURE',result)
        return json.loads(result.split(b'data: ',1)[1])['error']

    def test_deadline_reason_and_observed_numeric_timings(self):
        error=self.run_failure(now=200)
        self.assertEqual(error['reason'],'request_deadline_elapsed')
        self.assertEqual(error['resource_window']['request_window_seconds'],150)

    def test_authority_failure_is_not_falsely_labeled_revoked_or_deadline(self):
        self.assertEqual(self.run_failure(valid=False,now=300)['reason'],'owner_authority_check_failed')

    def test_unknown_error_and_stale_expires_are_not_guessed(self):
        error=self.run_failure()
        self.assertEqual(error['reason'],'upstream_or_lease_failure')
        self.assertNotIn('expires',error['resource_window'])

if __name__=='__main__':unittest.main()
