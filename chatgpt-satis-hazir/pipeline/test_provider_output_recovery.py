import io,json,types,unittest,threading,urllib.request
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from unittest.mock import patch
import provider_output_recovery as subject

BODY={'model':'fixture-model','stream':True,'messages':[{'role':'system','content':'Return the full result'},{'role':'user','content':'public task'}],'temperature':0}

class Response(io.BytesIO):
    status=200
    headers={'Content-Type':'text/event-stream'}

def stream(text,reason='stop',done=True,usage=12,parts=1):
    size=max(1,(len(text)+parts-1)//parts);frames=[]
    for i in range(0,len(text),size):frames.append({'choices':[{'index':0,'delta':{'content':text[i:i+size]},'finish_reason':None}]})
    frames.append({'choices':[{'index':0,'delta':{},'finish_reason':reason}]})
    if usage is not None:frames.append({'choices':[],'usage':{'completion_tokens':usage}})
    return Response(b''.join(subject.frame(x) for x in frames)+(b'data: [DONE]\n\n' if done else b''))

def continued_text(anchor,suffix):
    return json.dumps({'kanus_anchor':anchor},ensure_ascii=False,separators=(',',':'))+'\n'+suffix

class Transport:
    def __init__(self,replies):self.replies=iter(replies);self.calls=[]
    def forward(self,body):
        value=json.loads(body);self.calls.append(value)
        reply=next(self.replies)
        return reply(value) if callable(reply) else reply

def collect(transport,body=BODY):
    response=subject.RecoveryResponse(transport,json.dumps(body).encode());raw=b''
    while True:
        chunk=response.read1(11)
        if not chunk:break
        raw+=chunk
    response.close();text='';comments=[];frames=[]
    for line in raw.splitlines():
        if line.startswith(subject.COMMENT):comments.append(json.loads(line[len(subject.COMMENT):]))
        elif line.startswith(b'data: ') and line!=b'data: [DONE]':
            value=json.loads(line[6:]);frames.append(value)
            for choice in value.get('choices',[]):text+=choice.get('delta',{}).get('content','')
    return text,comments,frames,raw

class RecoveryTests(unittest.TestCase):
    def test_real_http_sender_preserves_existing_auth_and_reassembles_two_provider_streams(self):
        calls=[];first='{"result":"first';suffix=' second"}'
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append((data,self.headers.get('Authorization')))
                reply=stream(first,'length') if len(calls)==1 else stream(continued_text(first,suffix),parts=5)
                self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
                self.wfile.write(reply.read());self.wfile.flush()
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url='http://127.0.0.1:'+str(server.server_port)+'/v1/chat/completions'
        transport=types.SimpleNamespace(forward=lambda body:opener.open(urllib.request.Request(url,data=body,headers={'Authorization':'Bearer PUBLIC_INVALID_FIXTURE','Content-Type':'application/json'}),timeout=5))
        text,comments,_,raw=collect(transport)
        self.assertEqual(json.loads(text),{'result':'first second'})
        self.assertEqual(len(calls),2);self.assertTrue(all(auth=='Bearer PUBLIC_INVALID_FIXTURE' for _,auth in calls))
        self.assertEqual(calls[1][0]['messages'][:-2],BODY['messages'])
        self.assertEqual(comments[-1]['anchors_verified'],1);self.assertIn(b'[DONE]',raw)

    def test_normal_complete_reply_uses_exact_body_and_one_provider_call(self):
        t=Transport([stream('complete')]);text,comments,frames,raw=collect(t)
        self.assertEqual(text,'complete');self.assertEqual(t.calls,[BODY])
        self.assertEqual(comments[-1]['state'],'completed');self.assertIn(b'[DONE]',raw)
        self.assertFalse(comments[-1]['per_request_token_limit_removed'])

    def test_length_then_done_resumes_with_exact_anchor_and_preserves_all_context(self):
        first='{"files": ["first", "second';suffix='"]}'
        t=Transport([stream(first,'length',usage=2048),stream(continued_text(first,suffix),usage=7,parts=9)])
        text,comments,frames,raw=collect(t)
        self.assertEqual(text,first+suffix);self.assertEqual(json.loads(text),{'files':['first','second']})
        self.assertEqual(t.calls[1]['messages'][:len(BODY['messages'])],BODY['messages'])
        self.assertEqual(t.calls[1]['messages'][-2],{'role':'assistant','content':first})
        self.assertNotIn('max_tokens',t.calls[1]);self.assertEqual(t.calls[1]['temperature'],0)
        self.assertEqual(comments[-1]['anchors_verified'],1)
        self.assertEqual(comments[-1]['length_finishes'],1)
        self.assertEqual(comments[-1]['aggregate_provider_completion_tokens'],2055)
        self.assertEqual(raw.count(b'data: [DONE]'),1)
        self.assertNotIn(b'"finish_reason":"length"',raw)

    def test_missing_done_after_length_never_starts_another_call(self):
        t=Transport([stream('partial','length',done=False)])
        _,comments,_,raw=collect(t)
        self.assertEqual(len(t.calls),1);self.assertEqual(comments[-1]['error_code'],'missing_done')
        self.assertNotIn(b'[DONE]',raw)

    def test_wrong_anchor_never_emits_a_success_or_second_response_content(self):
        t=Transport([stream('partial','length'),stream('WRONG suffix')])
        text,comments,_,raw=collect(t)
        self.assertEqual(text,'partial');self.assertEqual(comments[-1]['error_code'],'anchor_mismatch')
        self.assertNotIn(b'[DONE]',raw)

    def test_anchor_without_suffix_is_not_progress(self):
        t=Transport([stream('partial','length'),stream(continued_text('partial',''))])
        _,comments,_,raw=collect(t)
        self.assertEqual(comments[-1]['error_code'],'no_progress');self.assertNotIn(b'[DONE]',raw)

    def test_missing_usage_is_not_invented_or_estimated_from_bytes(self):
        t=Transport([stream('start','length',usage=None),stream(continued_text('start',' end'),usage=5)])
        _,comments,frames,_=collect(t)
        self.assertFalse(comments[-1]['all_provider_usage_reported'])
        self.assertNotIn('aggregate_provider_completion_tokens',comments[-1])
        self.assertNotIn('usage',frames[-1])

    def test_provider_error_text_and_http_exceptions_never_leak_in_error_metadata(self):
        def fail(body):raise ValueError('PRIVATE_FIXTURE')
        for reply in [Response(subject.frame({'error':{'message':'PRIVATE_FIXTURE'}})),fail]:
            _,comments,_,raw=collect(Transport([reply]))
            self.assertEqual(comments[-1]['state'],'failed');self.assertNotIn(b'PRIVATE_FIXTURE',raw)
            self.assertNotIn(b'[DONE]',raw)

    def test_incomplete_or_unsupported_finish_never_becomes_stop(self):
        for reason in (None,'content_filter','tool_calls'):
            _,comments,_,raw=collect(Transport([stream('data',reason)]))
            self.assertEqual(comments[-1]['state'],'failed');self.assertNotIn(b'[DONE]',raw)

    def test_full_response_and_continuation_input_remain_bounded(self):
        with patch.object(subject,'MAX_CONTENT',8):
            _,comments,_,raw=collect(Transport([stream('ninebytes')]))
            self.assertEqual(comments[-1]['error_code'],'content_bounds');self.assertNotIn(b'[DONE]',raw)
        t=Transport([stream('partial','length')])
        with patch.object(subject,'MAX_INPUT',len(json.dumps(BODY).encode())+10):_,comments,_,raw=collect(t)
        self.assertEqual(len(t.calls),1);self.assertEqual(comments[-1]['error_code'],'input_bounds')

    def test_repeated_length_is_bounded_without_a_guessed_success(self):
        def reply(body):
            prior=body['messages'][-2]['content'] if len(body['messages'])>len(BODY['messages']) else ''
            return stream(continued_text(prior[-subject.ANCHOR_CHARS:],'x') if prior else 'x','length')
        t=Transport([reply]*3)
        with patch.object(subject,'MAX_CALLS',3):text,comments,_,raw=collect(t)
        self.assertEqual(text,'xxx');self.assertEqual(len(t.calls),3)
        self.assertEqual(comments[-1]['error_code'],'call_bounds');self.assertNotIn(b'[DONE]',raw)

    def test_cancel_before_send_or_after_length_stops_further_provider_calls(self):
        t=Transport([stream('partial','length')]);r=subject.RecoveryResponse(t,json.dumps(BODY).encode());r.close()
        self.assertEqual(r.read1(),b'');self.assertEqual(t.calls,[])
        t=Transport([stream('partial','length')]);r=subject.RecoveryResponse(t,json.dumps(BODY).encode())
        raw=b''
        while b'"state":"continuing"' not in raw:raw+=r.read1()
        r.close();self.assertEqual(r.read1(),b'');self.assertEqual(len(t.calls),1)

    def test_explicit_budget_is_never_reinterpreted_as_recovery(self):
        t=Transport([]);_,comments,_,raw=collect(t,dict(BODY,max_tokens=8192))
        self.assertEqual(t.calls,[]);self.assertEqual(comments[-1]['state'],'failed');self.assertNotIn(b'[DONE]',raw)

    def test_client_clone_does_not_modify_original_mapping_or_controller(self):
        class ManagedModelClient:
            def __init__(self,controller,clients):self.controller=controller;self.clients=clients
        original=object();other=object();client=ManagedModelClient(object(),{'a100':original,'other':other})
        with patch.object(subject,'verified_transport',return_value=Transport([])):
            clone=subject.recovery_client(client,types.SimpleNamespace(key='a100'))
        self.assertIs(client.clients['a100'],original);self.assertIs(clone.clients['other'],other)
        self.assertIs(clone.controller,client.controller)

    def test_json_header_preserves_quotes_backslashes_newlines_and_unicode_exactly(self):
        first='{"text":"quoted \\\" text\\n plus \\ path"}\n\tTürkçe'
        t=Transport([stream(first,'length'),stream(continued_text(first[-subject.ANCHOR_CHARS:],' suffix'),parts=23)])
        text,comments,_,raw=collect(t)
        self.assertEqual(text,first+' suffix');self.assertEqual(comments[-1]['anchors_verified'],1)
        self.assertEqual(comments[-1]['anchor_protocol'],'json_header');self.assertIn(b'[DONE]',raw)

    def test_unknown_fields_duplicate_keys_or_missing_header_do_not_pass(self):
        for header in ['{"kanus_anchor":"partial","extra":true}\nend','{"kanus_anchor":"wrong","kanus_anchor":"partial"}\nend','partial end']:
            _,comments,_,raw=collect(Transport([stream('partial','length'),stream(header)]))
            self.assertEqual(comments[-1]['state'],'failed');self.assertNotIn(b'[DONE]',raw)

    def test_oversized_original_body_stops_before_any_provider_request(self):
        t=Transport([])
        with patch.object(subject,'MAX_INPUT',10):_,comments,_,raw=collect(t)
        self.assertEqual(t.calls,[]);self.assertEqual(comments[-1]['error_code'],'input_bounds')

    def test_json_header_content_and_suffix_can_arrive_in_one_large_frame(self):
        suffix='x'*5000
        text,comments,_,raw=collect(Transport([stream('partial','length'),stream(continued_text('partial',suffix))]))
        self.assertEqual(text,'partial'+suffix);self.assertEqual(comments[-1]['state'],'completed')

    def test_null_delta_on_final_finish_frame_is_supported(self):
        response=Response(subject.frame({'choices':[{'delta':{'content':'ok'},'finish_reason':None}]})+subject.frame({'choices':[{'delta':None,'finish_reason':'stop'}]})+b'data: [DONE]\n\n')
        text,comments,_,raw=collect(Transport([response]))
        self.assertEqual(text,'ok');self.assertEqual(comments[-1]['state'],'completed')

    def test_three_segments_keep_exact_full_history_and_verify_both_json_headers(self):
        first='{"items":["first';middle='","second';last='"]}'
        t=Transport([stream(first,'length'),stream(continued_text(first,middle),'length',parts=11),stream(continued_text(first+middle,last),parts=13)])
        text,comments,_,raw=collect(t)
        self.assertEqual(json.loads(text),{'items':['first','second']})
        self.assertEqual(t.calls[2]['messages'][-2]['content'],first+middle)
        self.assertEqual(comments[-1]['anchors_verified'],2);self.assertEqual(comments[-1]['provider_calls'],3)
        self.assertEqual(raw.count(b'data: [DONE]'),1)

    def test_third_segment_wrong_json_anchor_retains_failure_without_success_frame(self):
        t=Transport([stream('first','length'),stream(continued_text('first',' second'),'length'),stream(continued_text('wrong',' third'))])
        text,comments,_,raw=collect(t)
        self.assertEqual(text,'first second');self.assertEqual(comments[-1]['error_code'],'anchor_mismatch')
        self.assertEqual(comments[-1]['anchors_verified'],1);self.assertNotIn(b'[DONE]',raw)

    def test_large_generated_history_is_windowed_but_full_result_and_original_messages_are_preserved(self):
        original=dict(BODY,messages=[{'role':'system','content':'original system '+('s'*6000)},{'role':'user','content':'original user '+('u'*6000)}])
        first='a'*12000;middle='b'*12000;last='c'*6000
        t=Transport([stream(first,'length'),stream(continued_text(first[-subject.ANCHOR_CHARS:],middle),'length'),stream(continued_text((first+middle)[-subject.ANCHOR_CHARS:],last))])
        text,comments,_,raw=collect(t,original)
        self.assertEqual(text,first+middle+last)
        for call,full in zip(t.calls[1:],(first,first+middle)):
            self.assertEqual(call['messages'][:-2],original['messages'])
            self.assertEqual(call['messages'][-2]['content'],subject.generated_tail(full))
            self.assertLessEqual(len(call['messages'][-2]['content'].encode()),4096)
        self.assertEqual(comments[-1]['max_generated_history_bytes'],4096)
        self.assertEqual(comments[-1]['anchors_verified'],2);self.assertTrue(comments[-1]['original_messages_preserved'])
        self.assertIn(b'[DONE]',raw)

    def test_generated_tail_remains_an_exact_valid_utf8_suffix(self):
        text='Türkçe🙂漢字'*3000;tail=subject.generated_tail(text)
        self.assertLessEqual(len(tail.encode()),4096);self.assertTrue(text.endswith(tail))
        self.assertTrue(tail.endswith(text[-subject.ANCHOR_CHARS:]))

    def test_anchor_failure_diagnostics_are_allowlisted_without_raw_header_values(self):
        t=Transport([stream('first','length'),stream(continued_text('PRIVATE_FIXTURE','suffix'))])
        _,comments,_,raw=collect(t)
        self.assertEqual(comments[-1]['anchor_failure_detail'],'anchor_value_mismatch')
        self.assertNotIn(b'PRIVATE_FIXTURE',raw);self.assertNotIn(b'[DONE]',raw)

if __name__=='__main__':unittest.main()
