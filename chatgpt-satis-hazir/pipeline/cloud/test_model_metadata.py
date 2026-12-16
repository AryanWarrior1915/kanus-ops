import json,unittest
import kanus_go_bridge as subject
import test_bridge as fixtures


class ModelMetadataTests(unittest.TestCase):
    def test_observed_context_is_projected_without_raw_provider_values_or_budget_claim(self):
        result=subject.model_metadata({'status':{'value':'loaded'},'max_model_len':32768,'owned_by':'vllm','root':'PRIVATE_FIXTURE','token':'PRIVATE_FIXTURE'},'fixture-model')
        self.assertEqual(result['provider_max_model_len'],32768)
        self.assertEqual(result['provider_owner_signal'],'vllm')
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result))
        self.assertNotIn('max_tokens',result)

    def test_missing_or_invalid_metadata_does_not_invent_a_provider_limit(self):
        for value in [None,True,'4096',-1,0,(1<<30)+1]:
            result=subject.model_metadata({'max_model_len':value,'owned_by':'PRIVATE_FIXTURE'},'fixture-model')
            self.assertNotIn('provider_max_model_len',result)
            self.assertNotIn('provider_owner_signal',result)

    def test_model_route_is_still_read_only_and_missing_metadata_stays_absent(self):
        helper=fixtures.BridgeTests();app,client=helper.make()
        result=json.loads(helper.invoke(app,'/kanus-go/v1/models'))
        self.assertEqual(helper.status,'200 OK')
        self.assertNotIn('provider_max_model_len',result['data'][0])
        self.assertEqual(client.controller.calls,['models'])
        self.assertEqual(app.registry.entries,{})


if __name__=='__main__':unittest.main()
