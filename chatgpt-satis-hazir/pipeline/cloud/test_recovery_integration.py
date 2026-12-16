import io,json,unittest
from unittest.mock import patch
import kanus_go_bridge as bridge
import provider_output_recovery as recovery
import test_controller_integration as fixtures
from test_provider_output_recovery import Transport,stream,continued_text

class RecoveryControllerTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ControllerIntegration();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.app.target['output_recovery']=True

    def invoke(self,default=True):
        f=self.f;data={'model':f.policy.model,'stream':True,'max_tokens':8192 if default else 16,'messages':[{'role':'user','content':'fixture'}]}
        raw=json.dumps(data).encode();status=[]
        env={'PATH_INFO':'/kanus-go/v1/chat/completions','REQUEST_METHOD':'POST','HTTP_AUTHORIZATION':'Bearer '+fixtures.KEY,'CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw)}
        if default:env['HTTP_X_KANUS_OUTPUT_POLICY']='model-default'
        result=f.app(env,lambda s,h:status.append(s))
        try:return status[0],b''.join(result)
        finally:
            if hasattr(result,'close'):result.close()

    def test_two_provider_calls_are_lazy_and_share_one_real_controller_lease(self):
        f=self.f;original=f.app.client.clients['a100']
        def first(body):
            self.assertEqual(f.provider.status,'RUNNING')
            self.assertEqual(len(f.store.view('a100')['leases']),1)
            return stream('partial','length')
        def second(body):
            self.assertEqual(len(f.store.view('a100')['leases']),1)
            return stream(continued_text('partial',' end'))
        t=Transport([first,second])
        with patch.object(bridge,'verified_transport',return_value=t),patch.object(recovery,'verified_transport',return_value=t),patch.object(f.controller,'acquire',wraps=f.controller.acquire) as acquire:
            status,body=self.invoke()
        self.assertEqual(status,'200 OK');self.assertIn(b'[DONE]',body)
        self.assertEqual(len(t.calls),2);self.assertEqual(acquire.call_count,1)
        self.assertEqual(f.provider.starts,1);self.assertEqual(f.store.view('a100')['leases'],{})
        self.assertEqual(f.app.registry.entries,{})
        self.assertIs(f.app.client.clients['a100'],original)

    def test_anchor_failure_releases_existing_lease_and_never_emits_done(self):
        t=Transport([stream('partial','length'),stream('different')])
        with patch.object(bridge,'verified_transport',return_value=t),patch.object(recovery,'verified_transport',return_value=t):status,body=self.invoke()
        self.assertIn(b'anchor_mismatch',body);self.assertNotIn(b'[DONE]',body)
        self.assertEqual(self.f.store.view('a100')['leases'],{})

    def test_explicit_budget_retains_existing_sender(self):
        t=Transport([]);seen=[]
        self.f.app.client.clients['a100']=lambda body:(seen.append(json.loads(body)) or fixtures.Response())
        with patch.object(bridge,'verified_transport',return_value=t),patch.object(recovery,'verified_transport') as wrap:status,body=self.invoke(False)
        wrap.assert_not_called();self.assertEqual(seen[0]['max_tokens'],16)
        self.assertIn(b'[DONE]',body);self.assertNotIn(recovery.COMMENT,body)

    def test_unknown_source_or_conflicting_policies_fail_readiness_without_vm_action(self):
        with patch.object(bridge,'verified_transport',side_effect=ValueError('private')):ready=self.f.app.readiness()
        self.assertFalse(ready['ready']);self.assertFalse(ready['output_recovery_adapter_verified'])
        self.f.app.target['native_output_context']=True
        with patch.object(bridge,'verified_transport',return_value=object()):self.assertFalse(self.f.app.readiness()['ready'])
        self.assertEqual(self.f.provider.starts,0)

if __name__=='__main__':unittest.main()
