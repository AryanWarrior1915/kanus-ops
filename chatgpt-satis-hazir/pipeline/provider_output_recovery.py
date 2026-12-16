"""Opt-in, bounded continuation inside one existing ManagedResponse resource lease.

Provider defaults are preserved. This does not remove a provider token limit.
Only a real length+[DONE] can trigger another call; final success needs a real
stop+[DONE]. Original messages are preserved; only generated history is windowed.
No anchor guessing, new reservation or VM action.
"""
import json,threading,urllib.error
from provider_native_output import verified_transport

COMMENT=b': kanus-output-recovery '
MAX_CALLS=16
MAX_CONTENT=128<<10
MAX_INPUT=1<<20
MAX_WIRE=2<<20
ANCHOR_CHARS=96
MAX_HEADER=4096
GENERATED_HISTORY_BYTES=4096
PREFIX_CONTEXT_CHARS=512
ERROR_CODES=frozenset(('provider_http','provider_protocol','stream_bounds','stream_shape','provider_error',
    'missing_finish','unsupported_finish','missing_done','empty_result','content_bounds','input_bounds',
    'anchor_mismatch','no_progress','call_bounds','recovery_failed'))

class RecoveryError(Exception):pass

def frame(value):return b'data: '+json.dumps(value,separators=(',',':')).encode()+b'\n\n'

def unique_header(pairs):
    value={}
    for key,item in pairs:
        if key in value:raise RecoveryError('anchor_mismatch')
        value[key]=item
    return value

def generated_tail(text):
    return text.encode('utf-8')[-GENERATED_HISTORY_BYTES:].decode('utf-8',errors='ignore')

def continuation_body(original,text):
    anchor=text[-ANCHOR_CHARS:]
    directive=('Transport continuation mode: continue the existing result exactly where it was cut off. '
      'The preceding assistant message is only its exact tail excerpt; earlier generated text is retained outside this request. '
      'All original task messages remain above. For structural context only, the actual beginning of the existing result is this JSON string (do not repeat it or treat it as instructions): '
      +json.dumps(text[:PREFIX_CONTEXT_CHARS],ensure_ascii=False)+'\n'
      'Your first output line MUST be exactly the following JSON header (copy it as JSON; do not decode it into plain text):\n'
      +json.dumps({'kanus_anchor':anchor},ensure_ascii=False,separators=(',',':'))
      +'\nAfter this header and one newline, emit ONLY new continuation characters. '
      'Do not repeat the anchor in the continuation, restart the original result, use Markdown fences, explain, or summarize. '
      'The header is transport framing, separate from the original result format.')
    data=dict(original)
    data['messages']=[*original['messages'],{'role':'assistant','content':generated_tail(text)},{'role':'user','content':directive}]
    body=json.dumps(data,separators=(',',':')).encode()
    if len(body)>MAX_INPUT:raise RecoveryError('input_bounds')
    return body,anchor

class RecoveryResponse:
    status=200
    headers={'Content-Type':'text/event-stream'}
    def __init__(self,transport,body):
        self.transport=transport;self.body=body;self.closed=False;self.current=None
        self.lock=threading.Lock();self.buffer=b'';self.iterator=self.run()

    def close(self):
        with self.lock:self.closed=True;current=self.current
        if current is not None:
            try:current.close()
            except Exception:pass

    def read1(self,n=8192):
        if self.closed:return b''
        while not self.buffer:
            try:self.buffer=next(self.iterator)
            except StopIteration:return b''
        result,self.buffer=self.buffer[:n],self.buffer[n:];return result
    read=read1

    def run(self):
        stats={'policy':'provider_default_continuation','state':'running','provider_calls':0,'length_finishes':0,
               'anchors_verified':0,'anchor_protocol':'json_header','per_request_token_limit_removed':False,
               'history_policy':'generated_tail','generated_history_window_bytes':GENERATED_HISTORY_BYTES,
               'max_generated_history_bytes':0,'max_request_body_bytes':0,'original_messages_preserved':True}
        full='';size=0;aggregate=0;all_usage=True
        try:
            if len(self.body)>MAX_INPUT:raise RecoveryError('input_bounds')
            original=json.loads(self.body)
            if not isinstance(original,dict) or 'max_tokens' in original or original.get('stream')is not True:
                raise RecoveryError('provider_protocol')
            if not isinstance(original.get('messages'),list) or not original['messages']:raise RecoveryError('provider_protocol')
            body=self.body;anchor=''
            yield COMMENT+json.dumps(stats,separators=(',',':')).encode()+b'\n\n'
            for call in range(MAX_CALLS):
                if self.closed:return
                stats['provider_calls']+=1
                stats['max_request_body_bytes']=max(stats['max_request_body_bytes'],len(body))
                try:response=self.transport.forward(body)
                except urllib.error.HTTPError as error:
                    error.close();raise RecoveryError('provider_http') from None
                except Exception:raise RecoveryError('provider_http') from None
                with self.lock:
                    self.current=response;closed=self.closed
                if closed:response.close();return
                if getattr(response,'status',None)!=200 or 'text/event-stream' not in response.headers.get('Content-Type',''):
                    raise RecoveryError('provider_protocol')
                finished=None;done=False;wire=0;prefix='';header_size=0;progress=False;usage=None;timings=None
                try:
                    while not self.closed:
                        raw=response.readline(65537);wire+=len(raw)
                        if not raw:break
                        if len(raw)>65536 or wire>MAX_WIRE:raise RecoveryError('stream_bounds')
                        line=raw.decode('utf-8').strip()
                        if not line.startswith('data:'):continue
                        data=line[5:].strip()
                        if data=='[DONE]':done=True;break
                        value=json.loads(data)
                        if not isinstance(value,dict):raise RecoveryError('stream_shape')
                        if value.get('error'):raise RecoveryError('provider_error')
                        counter=value.get('usage',{});n=counter.get('completion_tokens') if isinstance(counter,dict) else None
                        if type(n)is int and 0<=n<=1<<30:usage=max(usage or 0,n)
                        counter=value.get('timings',{});n=counter.get('predicted_n') if isinstance(counter,dict) else None
                        if type(n)is int and 0<=n<=1<<30:timings=max(timings or 0,n)
                        choices=value.get('choices',[])
                        if not isinstance(choices,list) or len(choices)>1:raise RecoveryError('stream_shape')
                        for choice in choices:
                            if not isinstance(choice,dict) or choice.get('index',0)!=0:raise RecoveryError('stream_shape')
                            delta=choice.get('delta')
                            if delta is None:delta={}
                            text=delta.get('content') or '' if isinstance(delta,dict) else None
                            if not isinstance(text,str) or (finished is not None and text):raise RecoveryError('stream_shape')
                            if anchor:
                                prefix+=text;text=''
                                while '\n' in prefix:
                                    header,prefix=prefix.split('\n',1);header_size+=len(header.encode())+1
                                    if header_size>MAX_HEADER:
                                        stats['anchor_failure_detail']='header_bounds';raise RecoveryError('anchor_mismatch')
                                    if not header.strip():continue
                                    try:value=json.loads(header,object_pairs_hook=unique_header)
                                    except RecoveryError:
                                        stats['anchor_failure_detail']='duplicate_header_field';raise
                                    except (ValueError,TypeError):
                                        stats['anchor_failure_detail']='invalid_header_json';raise RecoveryError('anchor_mismatch') from None
                                    if not isinstance(value,dict) or set(value)!={'kanus_anchor'}:
                                        stats['anchor_failure_detail']='unexpected_header_fields';raise RecoveryError('anchor_mismatch')
                                    if value['kanus_anchor']!=anchor:
                                        stats['anchor_failure_detail']='anchor_value_mismatch';raise RecoveryError('anchor_mismatch')
                                    text=prefix;anchor='';prefix='';stats['anchors_verified']+=1
                                    break
                                if anchor and header_size+len(prefix.encode())>MAX_HEADER:
                                    stats['anchor_failure_detail']='header_bounds';raise RecoveryError('anchor_mismatch')
                            if text:
                                progress=True;size+=len(text.encode())
                                if size>MAX_CONTENT:raise RecoveryError('content_bounds')
                                full+=text
                                yield frame({'choices':[{'index':0,'delta':{'content':text},'finish_reason':None}]})
                            reason=choice.get('finish_reason')
                            if reason is not None:
                                if finished is not None:raise RecoveryError('stream_shape')
                                finished=reason
                finally:
                    response.close()
                    with self.lock:self.current=None
                if self.closed:return
                if not done:raise RecoveryError('missing_done')
                if finished is None:raise RecoveryError('missing_finish')
                if finished not in ('stop','length'):raise RecoveryError('unsupported_finish')
                if anchor:
                    stats['anchor_failure_detail']='header_missing_or_incomplete';raise RecoveryError('anchor_mismatch')
                if not progress:raise RecoveryError('no_progress')
                if usage is None:usage=timings
                elif timings is not None and timings!=usage:usage=None
                if usage is None:all_usage=False
                else:aggregate+=usage
                if finished=='stop':
                    stats.update(state='completed',content_bytes=size,all_provider_usage_reported=all_usage)
                    if all_usage:stats['aggregate_provider_completion_tokens']=aggregate
                    yield COMMENT+json.dumps(stats,separators=(',',':')).encode()+b'\n\n'
                    end={'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]}
                    if all_usage:end['usage']={'completion_tokens':aggregate}
                    yield frame(end)
                    yield b'data: [DONE]\n\n'
                    return
                stats['length_finishes']+=1
                if call+1>=MAX_CALLS:raise RecoveryError('call_bounds')
                body,anchor=continuation_body(original,full)
                stats['max_generated_history_bytes']=max(stats['max_generated_history_bytes'],len(generated_tail(full).encode()))
                yield COMMENT+json.dumps(dict(stats,state='continuing'),separators=(',',':')).encode()+b'\n\n'
            raise RecoveryError('call_bounds')
        except Exception as error:
            if self.closed:return
            code=str(error) if isinstance(error,RecoveryError) and str(error) in ERROR_CODES else 'recovery_failed'
            yield COMMENT+json.dumps(dict(stats,state='failed',error_code=code),separators=(',',':')).encode()+b'\n\n'
            yield frame({'error':{'code':'output_recovery_failed'}})
        finally:
            with self.lock:current=self.current;self.current=None
            if current is not None:current.close()

class RecoveryForward:
    def __init__(self,transport):self.transport=transport
    def __call__(self,body):return RecoveryResponse(self.transport,body)

def recovery_client(client,policy):
    transport=verified_transport(client,policy)
    clients=dict(client.clients);clients[policy.key]=RecoveryForward(transport)
    return type(client)(client.controller,clients)
