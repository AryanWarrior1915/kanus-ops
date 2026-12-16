import contextlib,io,json,time,unittest
from unittest.mock import patch
import provider_context_probe as subject

def stream(finish='stop',done=True):
    frame={'choices':[{'index':0,'delta':{'content':'KANUS_OUTPUT_POLICY_OK PRIVATE_FIXTURE'},'finish_reason':finish}]}
    return io.BytesIO(('data: '+json.dumps(frame)+'\n\n'+('data: [DONE]\n\n' if done else '')).encode())

class ProviderContextProbeTests(unittest.TestCase):
    def test_complete_marker_proves_stream_only_and_not_unlimited_tokens(self):
        result=subject.stream_summary(stream(),time.monotonic()+5)
        self.assertEqual(result['model_stream'],'PASS')
        self.assertEqual(result['token_limit_removed'],'NOT VERIFIED')
        self.assertEqual(result['project_creation'],'NOT TESTED')
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result))

    def test_length_and_missing_done_never_pass(self):
        for response in [stream('length'),stream(done=False)]:
            result=subject.stream_summary(response,time.monotonic()+5)
            self.assertEqual(result['model_stream'],'FAIL')

    def test_metadata_projects_only_known_model_and_observed_context(self):
        listing={'data':[{'id':subject.MODEL,'status':{'value':'loaded'},'provider_max_model_len':32768,'provider_owner_signal':'vllm','root':'PRIVATE_FIXTURE'},{'id':'other','provider_max_model_len':4096}]}
        with patch.object(subject,'get',return_value=(200,{},json.dumps(listing).encode())):
            result=subject.read_models('public-invalid-fixture')
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['provider_max_model_len'],32768)
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result))

    def test_metadata_only_does_not_submit_a_model_request(self):
        with patch.object(subject,'get',return_value=(200,{'X-KANUS-Managed-Origin':subject.ORIGIN},b'ok')),patch.object(subject,'owner_credential',return_value='public-invalid-fixture'),patch.object(subject,'read_models',return_value=[{'id':subject.MODEL,'status':'unloaded'}]),patch.object(subject,'model_test') as request,contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(subject.run(False))
        request.assert_not_called()

    def test_wrong_public_origin_blocks_before_reading_owner_credential(self):
        with patch.object(subject,'get',return_value=(200,{'X-KANUS-Managed-Origin':'https://other.run.app'},b'ok')),patch.object(subject,'owner_credential') as credential:
            with self.assertRaises(subject.Guard):subject.run(True)
        credential.assert_not_called()

    def test_model_request_uses_same_model_default_envelope_as_the_panel(self):
        response=stream();response.status=200;response.headers={'Content-Type':'text/event-stream','X-KANUS-Output-Policy':'model-default'}
        class Context:
            def __enter__(self):return response
            def __exit__(self,*args):response.close()
        with patch.object(subject.OPENER,'open',return_value=Context()) as opened,contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertTrue(subject.model_test('public-invalid-fixture'))
        request=opened.call_args.args[0];payload=json.loads(request.data)
        self.assertEqual(payload['max_tokens'],8192)
        self.assertEqual(request.get_header('X-kanus-output-policy'),'model-default')
        self.assertNotIn('public-invalid-fixture',printed.getvalue())
        self.assertNotIn('PRIVATE_FIXTURE',printed.getvalue())

if __name__=='__main__':unittest.main()
