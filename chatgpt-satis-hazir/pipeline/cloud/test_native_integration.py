import io,json,unittest
from unittest.mock import patch
import kanus_go_bridge as bridge
import provider_native_output as native
import test_controller_integration as fixtures
import test_provider_native_output as policy_fixtures

class NativeControllerTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.ControllerIntegration();self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.app.target['native_output_context']=True
        self.transport=policy_fixtures.Transport()
        def models():
            self.assertEqual(self.fixture.provider.status,'RUNNING')
            return {'data':[{'id':self.fixture.policy.model,'owned_by':'llamacpp'}]}
        self.transport.models=models
        def forward(body):
            self.transport.sent.append(json.loads(body));return fixtures.Response()
        self.transport.forward=forward

    def invoke(self,default=True):
        f=self.fixture
        payload={'model':f.policy.model,'stream':True,'max_tokens':8192 if default else 16,'messages':[{'role':'user','content':'fixture'}]}
        raw=json.dumps(payload).encode();status=[]
        env={'PATH_INFO':'/kanus-go/v1/chat/completions','REQUEST_METHOD':'POST','HTTP_AUTHORIZATION':'Bearer '+fixtures.KEY,'CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw)}
        if default:env['HTTP_X_KANUS_OUTPUT_POLICY']='model-default'
        stream=f.app(env,lambda s,h:status.append(s))
        try:return status[0],b''.join(stream)
        finally:
            if hasattr(stream,'close'):stream.close()

    def test_native_metadata_is_lazy_after_real_controller_start_and_lease_releases(self):
        original=self.fixture.app.client.clients['a100']
        with patch.object(bridge,'verified_transport',return_value=self.transport),patch.object(native,'verified_transport',return_value=self.transport):
            status,body=self.invoke()
        self.assertEqual(status,'200 OK')
        self.assertIn(b'"policy":"native_context"',body)
        self.assertIn(b'[DONE]',body)
        self.assertEqual(self.transport.sent[0]['max_tokens'],4059)
        self.assertEqual(self.fixture.provider.starts,1)
        self.assertEqual(self.fixture.store.view('a100')['leases'],{})
        self.assertIs(self.fixture.app.client.clients['a100'],original)

    def test_failed_native_count_releases_real_lease_without_a_generation_fallback(self):
        self.transport.count=self.transport.context
        with patch.object(bridge,'verified_transport',return_value=self.transport),patch.object(native,'verified_transport',return_value=self.transport):
            status,body=self.invoke()
        self.assertIn(b'native_context_exhausted',body)
        self.assertNotIn(b'[DONE]',body)
        self.assertEqual(self.transport.sent,[])
        self.assertEqual(self.fixture.store.view('a100')['leases'],{})

    def test_explicit_budget_uses_original_client_even_when_native_mode_is_enabled(self):
        seen=[]
        self.fixture.app.client.clients['a100']=lambda body:(seen.append(json.loads(body)) or fixtures.Response())
        with patch.object(bridge,'verified_transport',return_value=self.transport),patch.object(native,'verified_transport') as native_transport:
            status,body=self.invoke(default=False)
        native_transport.assert_not_called()
        self.assertIn(b'[DONE]',body);self.assertNotIn(native.COMMENT,body)
        self.assertEqual(seen[0]['max_tokens'],16)

    def test_unknown_native_adapter_is_not_a_ready_candidate(self):
        with patch.object(bridge,'verified_transport',side_effect=native.NativePolicyError('worker_sender_identity_unverified')):
            ready=self.fixture.app.readiness()
        self.assertFalse(ready['ready']);self.assertFalse(ready['native_adapter_verified'])
        self.assertEqual(self.fixture.provider.starts,0)

if __name__=='__main__':unittest.main()
