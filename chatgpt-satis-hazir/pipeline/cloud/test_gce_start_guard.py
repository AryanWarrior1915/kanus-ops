"""Synthetic provider interface + actual archived controller/SQLite. No GCP RPC."""
import copy,dataclasses,hashlib,inspect,json,pathlib,threading,unittest,urllib.parse,urllib.request
from unittest.mock import patch
import gce_start_guard as subject
import kanus_go_bridge as bridge
import test_daily_starts_policy as daily_fixtures

# New fixture only, NOT a recovered/original GCEProvider implementation.
class GCEProvider:
    def __init__(self,backend):self.backend=backend;self.transport=self._http
    def _http(self,method,path,body=None):
        request=urllib.request.Request('https://compute.googleapis.com/compute/'+path,method=method)
        return self.backend(method,path,body)
    def describe(self,p):return {'id':p.instance_id,'status':self.backend.status,'started_at':1000 if self.backend.status=='RUNNING' else None}
    def start(self,p,operation_id):return self.transport('POST','v1/projects/'+p.project+'/zones/'+p.zone+'/instances/'+p.instance+'/start?'+urllib.parse.urlencode({'requestId':operation_id}),{})
    def stop(self,p,operation_id):raise AssertionError('stop must not be added by this guard')
    def model_ready(self,p):return self.backend.status=='RUNNING'

class Backend:
    def __init__(self,p):self.p=p;self.status='TERMINATED';self.posts=[];self.gets=[];self.operations={};self.polls={};self.fail=True;self.list_duplicate=False;self.complete_after=2
    def operation(self,request_id):
        name='operation-'+str(len(self.posts))
        return {'name':name,'selfLink':'https://www.googleapis.com/compute/v1/projects/'+self.p.project+'/zones/'+self.p.zone+'/operations/'+name,'targetLink':'https://www.googleapis.com/compute/v1/projects/'+self.p.project+'/zones/'+self.p.zone+'/instances/'+self.p.instance,'targetId':self.p.instance_id,'clientOperationId':request_id,'operationType':'start','status':'PENDING'}
    def __call__(self,method,path,body=None):
        if method=='POST':
            rid=urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)['requestId'][0]
            self.posts.append(rid);op=self.operation(rid);self.operations[op['name']]=op;self.polls[op['name']]=0
            return copy.deepcopy(op)
        self.gets.append(path)
        if '?' in path:
            query=urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
            matches=[copy.deepcopy(op) for op in self.operations.values() if op['clientOperationId'] in query['filter'][0]]
            return {'items':matches*2 if self.list_duplicate else matches}
        name=path.rsplit('/',1)[1];op=self.operations[name];self.polls[name]+=1
        if op['status']!='DONE' and self.polls[name]>=self.complete_after:
            op['status']='DONE'
            if self.fail:op.update(httpErrorStatusCode=503,error={'errors':[{'code':'ZONE_RESOURCE_POOL_EXHAUSTED_WITH_DETAILS','message':'PRIVATE_FIXTURE'}]})
            else:self.status='RUNNING'
        return copy.deepcopy(op)

class GuardIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=daily_fixtures.DailyStartsPolicyTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.f=self.fixture.f;self.backend=Backend(self.f.policy);self.provider=GCEProvider(self.backend)
        self.f.controller.provider=self.provider
        fixture_digest=hashlib.sha256(pathlib.Path(inspect.getsourcefile(GCEProvider)).read_bytes()).hexdigest()
        prefix=subject.verified_prefix(self.provider,fixture_digest)
        self.guard=subject.GuardedGCEProvider(self.f.controller,prefix);self.f.controller.provider=self.guard
        self.f.app.target['provider_start_guard']=True
    def call(self):
        with patch.object(bridge,'verified_transport',return_value=object()):return self.f.call()
    def error(self,body):
        self.assertNotIn(b'[DONE]',body)
        values=[json.loads(line[6:])['error'] for line in body.splitlines() if line.startswith(b'data: ') and b'managed_request_failed' in line]
        self.assertEqual(len(values),1);return values[0]
    def test_async_capacity_failure_finishes_after_two_polls_not_full_boot_deadline(self):
        f=self.f;start=f.now[0];status,body=self.call();error=self.error(body)
        self.assertEqual(status,'200 OK');self.assertEqual(error['reason'],'provider_capacity_unavailable')
        self.assertNotIn(b'PRIVATE_FIXTURE',body);self.assertEqual(len(self.backend.posts),1)
        self.assertLess(f.now[0]-start,5);self.assertEqual(f.store.view('a100')['starts'],7)
        state=f.store.view('a100');self.assertEqual(state['leases'],{})
        self.assertEqual(state['op']['provider_operation']['failure_code'],'provider_capacity_unavailable')
        self.assertEqual(error['lifecycle']['boot_limit_seconds'],480)
    def test_next_explicit_request_repairs_confirmed_failure_and_uses_one_fresh_id(self):
        self.call();f=self.f;old=self.backend.posts[0];before=f.store.view('a100')
        self.backend.fail=False;f.now[0]=5000;f.store.watchdog_beat(f.now[0])
        status,body=self.call()
        self.assertEqual(status,'200 OK');self.assertIn(b'[DONE]',body)
        self.assertEqual(len(self.backend.posts),2);self.assertNotEqual(self.backend.posts[-1],old)
        state=f.store.view('a100');self.assertEqual(state['starts'],8);self.assertGreaterEqual(state['day_seconds'],before['day_seconds'])
        self.assertEqual(state['leases'],{});self.assertIsNone(state['op'])
        self.assertEqual((f.policy.max_uptime_seconds,f.policy.idle_seconds,f.policy.request_seconds,f.policy.lease_seconds,f.policy.capacity),(3600,600,1200,60,10))
    def test_legacy_failed_intent_without_operation_name_is_found_read_only(self):
        self.call();f=self.f;f.store.change('a100',lambda s:s['op'].pop('provider_operation'))
        self.backend.fail=False;status,body=self.call()
        self.assertIn(b'[DONE]',body);self.assertEqual(len(self.backend.posts),2)
        self.assertTrue(any('clientOperationId' in path and 'targetId' in path for path in self.backend.gets))
    def test_ambiguous_history_cannot_clear_intent_or_start_another_vm(self):
        self.call();f=self.f;f.store.change('a100',lambda s:s['op'].pop('provider_operation'))
        before=f.store.view('a100');self.backend.list_duplicate=True
        status,body=self.call()
        self.assertEqual(status,'503 Service Unavailable');self.assertEqual(json.loads(body)['reason'],'provider_operation_unverified')
        self.assertEqual(len(self.backend.posts),1);self.assertEqual(f.store.view('a100'),before)
    def test_wrong_target_operation_cannot_clear_failed_intent(self):
        self.call();before=self.f.store.view('a100')
        op=next(iter(self.backend.operations.values()));op['targetId']='123456'
        status,body=self.call();self.assertEqual(status,'503 Service Unavailable')
        self.assertEqual(json.loads(body)['reason'],'provider_operation_unverified')
        self.assertEqual(self.f.store.view('a100'),before);self.assertEqual(len(self.backend.posts),1)
    def test_active_other_lease_prevents_recovery_mutation(self):
        self.call();f=self.f
        f.store.change('a100',lambda s:s['leases'].update({'public-other':{'expires':f.now[0]+60,'deadline':f.now[0]+1200}}))
        before=f.store.view('a100');self.guard.repair_before_admission(f.policy,'public-authorized')
        self.assertEqual(f.store.view('a100'),before);self.assertEqual(len(self.backend.posts),1)
    def test_pending_operation_without_confirmed_error_is_not_cleared(self):
        self.call();f=self.f;op=next(iter(self.backend.operations.values()));op.pop('error');op.pop('httpErrorStatusCode');op['status']='DONE'
        before=f.store.view('a100');status,body=self.call()
        self.assertEqual(status,'503 Service Unavailable');self.assertEqual(json.loads(body)['reason'],'provider_start_pending')
        self.assertEqual(f.store.view('a100'),before);self.assertEqual(len(self.backend.posts),1)
    def test_authorization_is_checked_before_any_recovery_metadata_request(self):
        self.call();before=len(self.backend.gets)
        self.f.controller.authorize=lambda rid:False
        with self.assertRaisesRegex(subject.StartFailure,'owner_authority_check_failed'):self.guard.repair_before_admission(self.f.policy,'denied')
        self.assertEqual(len(self.backend.gets),before)
    def test_production_source_pin_refuses_synthetic_fixture(self):
        with self.assertRaisesRegex(subject.StartFailure,'unverified'):subject.verified_prefix(self.provider)
    def test_pending_operation_respects_existing_boot_deadline_without_new_start(self):
        f=self.f;fields=dataclasses.asdict(f.policy);fields.update(boot_seconds=3,request_seconds=600)
        f.policy=type(f.policy)(**fields);f.controller.policies={'a100':f.policy};self.backend.p=f.policy
        self.backend.complete_after=99999;started=f.now[0]
        _,body=self.call();error=self.error(body)
        self.assertEqual(error['reason'],'startup_deadline_elapsed')
        self.assertLessEqual(f.now[0]-started,4);self.assertEqual(len(self.backend.posts),1)
        self.assertNotIn('failure_code',f.store.view('a100')['op']['provider_operation'])
    def test_cancellation_stops_polling_and_never_stops_vm_or_clears_pending_intent(self):
        f=self.f;rid='public-cancel-fixture';f.controller.acquire(rid,f.policy.model)
        f.controller._observe(f.policy,self.provider.describe(f.policy));op=f.controller._claim(f.policy,'start')
        event=threading.Event();original=f.controller.sleep
        def sleep(n):original(n);event.set()
        f.controller.sleep=sleep;self.backend.complete_after=99999
        try:
            with self.guard.request_scope(f.policy,rid,event):
                with self.assertRaisesRegex(subject.StartFailure,'request_canceled'):self.guard.start(f.policy,op['id'])
        finally:f.controller.release(f.policy,rid)
        self.assertEqual(len(self.backend.posts),1);self.assertEqual(f.store.view('a100')['op']['id'],op['id'])
        self.assertEqual(f.store.view('a100')['leases'],{})
    def test_another_active_request_receives_same_failure_without_post_retry(self):
        self.call();f=self.f;f.store.change('a100',lambda s:s['leases'].update({'public-other':{'expires':f.now[0]+60,'deadline':f.now[0]+1200}}))
        _,body=self.call();self.assertEqual(self.error(body)['reason'],'provider_capacity_unavailable')
        self.assertEqual(len(self.backend.posts),1);self.assertEqual(f.store.view('a100')['starts'],7)
        self.assertIn('public-other',f.store.view('a100')['leases'])
    def test_http503_without_error_code_does_not_invent_capacity_and_wrong_links_are_refused(self):
        self.assertEqual(self.guard.failure_code({'status':'DONE','httpErrorStatusCode':503}),'provider_start_failed')
        self.assertEqual(self.guard.failure_code({'status':'DONE','error':{'errors':[{'code':'QUOTA_EXCEEDED'}]}}),'provider_quota_exceeded')
        with self.assertRaises(subject.StartFailure):self.guard.checked_link('https://evil.invalid/path','/path')

    def test_status_read_of_failed_operation_does_not_modify_state_or_send_start(self):
        self.call();f=self.f;before=f.store.view('a100');posts=len(self.backend.posts)
        result=self.guard.operation_status(f.policy)
        self.assertEqual(result['state'],'failed');self.assertTrue(result['recovery_eligible'])
        self.assertEqual(result['provider_failure_code'],'provider_capacity_unavailable')
        self.assertFalse(result['state_write_sent']);self.assertFalse(result['provider_action_sent'])
        self.assertEqual(f.store.view('a100'),before);self.assertEqual(len(self.backend.posts),posts)
    def test_already_canceled_context_never_sends_start(self):
        f=self.f;rid='public-cancel-before';f.controller.acquire(rid,f.policy.model)
        f.controller._observe(f.policy,self.provider.describe(f.policy));op=f.controller._claim(f.policy,'start')
        event=threading.Event();event.set()
        try:
            with self.guard.request_scope(f.policy,rid,event):
                with self.assertRaisesRegex(subject.StartFailure,'request_canceled'):self.guard.start(f.policy,op['id'])
        finally:f.controller.release(f.policy,rid)
        self.assertEqual(self.backend.posts,[])

    def test_conflicting_epoch_does_not_clear_state(self):
        self.call();f=self.f;before=f.store.view('a100');original=self.guard.delegate.describe
        def racing(p):
            value=original(p);f.store.change('a100',lambda s:s.update(epoch=s['epoch']+1));return value
        with patch.object(self.guard.delegate,'describe',side_effect=racing):self.guard.repair_before_admission(f.policy,'public-authorized')
        after=f.store.view('a100');self.assertEqual(after['op'],before['op']);self.assertEqual(after['starts'],before['starts'])

if __name__=='__main__':unittest.main()
