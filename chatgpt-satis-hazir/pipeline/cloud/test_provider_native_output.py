import io,json,pathlib,tempfile,threading,types,unittest,urllib.request,hashlib
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import Mock,patch
import provider_native_output as subject

MODEL='fixture-model'
BODY={'model':MODEL,'stream':True,'messages':[{'role':'user','content':'PRIVATE_PROMPT_FIXTURE'}]}

class Response(io.BytesIO):
    status=200
    headers={'Content-Type':'text/event-stream'}
    def __init__(self):super().__init__(b'data: original-provider-frame\n\n')

class Transport:
    def __init__(self,profile='llama'):
        self.profile=profile;self.sent=[];self.calls=[];self.count=37;self.context=4096
    def models(self):return {'data':[{'id':MODEL,'owned_by':'llamacpp' if self.profile=='llama' else 'vllm','root':'PRIVATE_FIXTURE','max_model_len':self.context}]}
    def json(self,path,data=None):
        self.calls.append((path,data))
        if path=='/props':
            if self.profile!='llama':return None,404
            return {'default_generation_settings':{'n_ctx':self.context,'params':{'n_predict':2048}},'total_slots':2,'model_path':'PRIVATE_FIXTURE'},200
        if path=='/apply-template':return {'prompt':'PRIVATE_RENDERED_FIXTURE'},200
        if self.profile=='llama':return {'tokens':list(range(self.count))},200
        return {'tokens':list(range(self.count)),'count':self.count,'max_model_len':self.context},200
    def forward(self,body):self.sent.append(json.loads(body));return Response()

def collect(response):
    output=b''
    while True:
        part=response.read1(7)
        if not part:break
        output+=part
    response.close()
    comment=output.split(b'\n',1)[0]
    return json.loads(comment[len(subject.COMMENT):]),output

class NativePolicyTests(unittest.TestCase):
    def test_llama_uses_exact_chat_template_and_bos_count_overriding_positive_default(self):
        t=Transport();caps,raw=collect(subject.NativeForward(t)(json.dumps(BODY).encode()))
        self.assertEqual(caps['policy'],'native_context')
        self.assertEqual(caps['provider_default_output_tokens'],2048)
        self.assertEqual(t.sent[0]['max_tokens'],4059)
        self.assertEqual(t.sent[0]['messages'],BODY['messages'])
        self.assertEqual(t.calls[2][1],{'content':'PRIVATE_RENDERED_FIXTURE','add_special':True,'parse_special':True,'with_pieces':False})
        self.assertNotIn('PRIVATE',json.dumps(caps))
        self.assertTrue(raw.endswith(b'data: original-provider-frame\n\n'))

    def test_chat_tokenizer_profile_uses_reported_count_and_native_context(self):
        t=Transport('chat');caps,_=collect(subject.NativeForward(t)(json.dumps(BODY).encode()))
        self.assertEqual(caps['provider_profile'],'chat-tokenizer-context-compatible')
        self.assertEqual(t.sent[0]['max_tokens'],t.context-t.count)
        self.assertEqual(t.sent[0]['stream_options'],{'include_usage':True})
        self.assertFalse(t.calls[1][1]['add_special_tokens'])

    def test_no_generation_on_full_context_and_no_truncation_or_fallback(self):
        t=Transport();t.count=t.context
        caps,raw=collect(subject.NativeForward(t)(json.dumps(BODY).encode()))
        self.assertEqual(caps['policy'],'unavailable')
        self.assertEqual(caps['error_code'],'native_context_exhausted')
        self.assertEqual(t.sent,[])
        self.assertNotIn(b'[DONE]',raw)

    def test_both_metadata_paths_404_never_fall_back_to_a_generation_request(self):
        t=Transport('chat');t.json=lambda path,data=None:(None,404)
        caps,raw=collect(subject.NativeForward(t)(json.dumps(BODY).encode()))
        self.assertEqual(caps['policy'],'unavailable')
        self.assertEqual(caps['props_http_status'],404)
        self.assertEqual(caps['tokenize_http_status'],404)
        self.assertEqual(caps['error_code'],'native_tokenizer_unavailable')
        self.assertEqual(t.sent,[])
        self.assertNotIn(b'[DONE]',raw)

    def test_unlisted_model_is_not_silently_mapped_to_another_model(self):
        t=Transport();t.models=lambda:{'data':[{'id':'other'}]}
        caps,_=collect(subject.NativeForward(t)(json.dumps(BODY).encode()))
        self.assertEqual(caps['error_code'],'model_identity_unverified')
        self.assertEqual(t.calls,[]);self.assertEqual(t.sent,[])

    def test_mismatched_tokenizer_count_or_model_context_prevents_generation(self):
        for field in ('count','context'):
            t=Transport('chat');original=t.json
            def fetch(path,data=None):
                value,status=original(path,data)
                if path=='/tokenize':value['count' if field=='count' else 'max_model_len']+=1
                return value,status
            t.json=fetch
            caps,_=collect(subject.NativeForward(t)(json.dumps(BODY).encode()))
            self.assertEqual(caps['policy'],'unavailable');self.assertEqual(t.sent,[])

    def test_unknown_native_error_text_is_not_disclosed(self):
        t=Transport()
        def fail():raise subject.NativePolicyError('PRIVATE_FIXTURE')
        t.models=fail
        caps,raw=collect(subject.NativeForward(t)(json.dumps(BODY).encode()))
        self.assertNotIn(b'PRIVATE',raw)
        self.assertEqual(caps['error_code'],'native_policy_failed')

    def test_existing_explicit_budget_cannot_be_reinterpreted_as_native(self):
        t=Transport();body=dict(BODY,max_tokens=8192)
        caps,_=collect(subject.NativeForward(t)(json.dumps(body).encode()))
        self.assertEqual(caps['error_code'],'native_request_shape');self.assertEqual(t.calls,[])

    def test_clone_is_per_request_and_never_changes_original_client_mapping(self):
        class ManagedModelClient:
            def __init__(self,controller,clients):self.controller=controller;self.clients=clients
        original=lambda body:Response();other=lambda body:Response()
        client=ManagedModelClient(object(),{'a100':original,'other':other})
        with patch.object(subject,'verified_transport',return_value=Transport()):clone=subject.native_client(client,types.SimpleNamespace(key='a100'))
        self.assertIs(client.clients['a100'],original)
        self.assertIs(clone.clients['other'],other)
        self.assertIs(clone.controller,client.controller)
        self.assertIsInstance(clone.clients['a100'],subject.NativeForward)

    def test_unknown_managed_client_source_is_refused(self):
        client=Mock()
        with self.assertRaises(subject.NativePolicyError):subject.verified_transport(client,types.SimpleNamespace(key='a100'))

    def test_bad_token_ids_are_rejected(self):
        for value in [None,[],[True],[-1],['1']]:
            with self.assertRaises(subject.NativePolicyError):subject.token_count(value)


class HTTPTransportTests(unittest.TestCase):
    def test_actual_same_origin_http_protocol_preserves_auth_and_uses_native_budget(self):
        calls=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def answer(self,value):
                body=json.dumps(value).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(body)
            def do_GET(self):
                calls.append((self.path,None,self.headers.get('Authorization')))
                if self.path=='/v1/models':self.answer({'data':[{'id':MODEL,'max_model_len':32768,'owned_by':'vllm'}]})
                else:self.send_response(404);self.end_headers()
            def do_POST(self):
                payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append((self.path,payload,self.headers.get('Authorization')))
                if self.path=='/tokenize':self.answer({'count':100,'max_model_len':32768,'tokens':list(range(100))})
                else:
                    self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers();self.wfile.write(b'data: original-provider-frame\n\n')
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        base='http://127.0.0.1:'+str(server.server_port);headers={'Authorization':'Bearer public-invalid-worker-fixture','Content-Type':'application/json'}
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def forward(body):return opener.open(urllib.request.Request(base+'/v1/chat/completions',data=body,headers=headers))
        forward.models=lambda:opener.open(urllib.request.Request(base+'/v1/models',headers=headers))
        transport=subject.WorkerTransport(forward,base,headers,opener)
        caps,_=collect(subject.NativeForward(transport)(json.dumps(BODY).encode()))
        self.assertEqual(caps['requested_output_tokens'],32668)
        self.assertEqual(calls[-1][1]['max_tokens'],32668)
        self.assertTrue(all(row[2]=='Bearer public-invalid-worker-fixture' for row in calls))
        self.assertEqual([row[0] for row in calls],['/v1/models','/props','/tokenize','/v1/chat/completions'])

    def test_mutating_properties_endpoint_is_never_available(self):
        opener=Mock();transport=subject.WorkerTransport(Mock(),'https://fixture.invalid',{},opener)
        with self.assertRaises(subject.NativePolicyError):transport.json('/props',{'n_predict':-1})
        opener.open.assert_not_called()

class SourceGuardSmokeTests(unittest.TestCase):
    def test_guard_smoke_compiles_only_verified_definitions_and_never_opens_a_socket(self):
        worker='''
def worker_client(base,token='',ca_file=None):
    opener=urllib.request.build_opener()
    headers={'Authorization':'Bearer '+token}
    def forward(body):return opener.open(urllib.request.Request(base,data=body,headers=headers))
    forward.models=lambda:opener.open(urllib.request.Request(base,headers=headers))
    return forward
'''
        managed=(pathlib.Path(__file__).parent/'reference/managed_inference.py').read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            w=pathlib.Path(folder)/'worker.py';w.write_text(worker)
            m=pathlib.Path(folder)/'managed.py';m.write_bytes(managed)
            self.assertEqual(hashlib.sha256(managed).hexdigest(),subject.MANAGED_SOURCE)
            with patch.object(pathlib.Path,'glob',return_value=[w,m]),patch.object(subject,'WORKER_SOURCE',hashlib.sha256(w.read_bytes()).hexdigest()),patch.object(urllib.request.OpenerDirector,'open',side_effect=AssertionError('network not permitted')) as opened:
                result=subject.source_guard_smoke()
        opened.assert_not_called()
        self.assertTrue(result['native_source_guard'])
        self.assertFalse(result['network_used'])
        self.assertNotIn('_kanus_native_guard_worker_client',subject.sys.modules)

    def test_guard_smoke_never_accepts_missing_sources_as_a_pass(self):
        with patch.object(pathlib.Path,'glob',return_value=[]):result=subject.source_guard_smoke()
        self.assertFalse(result['native_source_guard'])
        self.assertEqual(result['reason'],'verified_source_missing')

if __name__=='__main__':unittest.main()
