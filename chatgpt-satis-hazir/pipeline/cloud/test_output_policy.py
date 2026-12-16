import io,json,unittest
import test_bridge as fixtures

class OutputPolicyTests(unittest.TestCase):
    def test_explicit_budget_is_preserved_without_false_model_default_acknowledgement(self):
        helper=fixtures.BridgeTests();app,client=helper.make();seen=[]
        original=client.metered
        def capture(body,identifier):
            seen.append(json.loads(body));return original(body,identifier)
        client.metered=capture
        helper.invoke(app,'/kanus-go/v1/chat/completions','POST',payload=helper.request())
        self.assertEqual(helper.status,'200 OK')
        self.assertNotIn('X-KANUS-Output-Policy',helper.headers)
        self.assertEqual(seen[0]['max_tokens'],16)

    def test_model_metadata_is_not_an_output_policy_acknowledgement(self):
        helper=fixtures.BridgeTests();app,client=helper.make()
        helper.invoke(app,'/kanus-go/v1/models')
        self.assertEqual(helper.status,'200 OK')
        self.assertNotIn('X-KANUS-Output-Policy',helper.headers)

    def test_model_default_removes_legacy_token_field_before_provider(self):
        helper=fixtures.BridgeTests();app,client=helper.make();seen=[]
        original=client.metered
        def capture(body,identifier):
            seen.append(json.loads(body));return original(body,identifier)
        client.metered=capture
        payload=helper.request();payload['max_tokens']=8192
        raw=json.dumps(payload).encode();response={}
        def start(status,headers):response.update(status=status,headers=dict(headers))
        stream=app({'PATH_INFO':'/kanus-go/v1/chat/completions','REQUEST_METHOD':'POST','HTTP_AUTHORIZATION':'Bearer us1.e30.invalid','HTTP_X_KANUS_OUTPUT_POLICY':'model-default','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw)},start)
        try:body=b''.join(stream)
        finally:
            if hasattr(stream,'close'):stream.close()
        self.assertEqual(response['status'],'200 OK')
        self.assertEqual(response['headers']['X-KANUS-Output-Policy'],'model-default')
        self.assertNotIn('max_tokens',seen[0])
        self.assertIn(b'[DONE]',body)
        self.assertEqual(client.controller.policy.max_uptime_seconds,1800)
        self.assertEqual(client.controller.policy.idle_seconds,600)

if __name__=='__main__':unittest.main()
