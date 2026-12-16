"""NEW opt-in native context policy; no source recovery or vendor identity claim.

API references: vLLM /tokenize (count, max_model_len, tokens); llama.cpp
GET /props, POST /apply-template and POST /tokenize. These are capability
profiles, not assumptions about a deployed engine/version. Every request is
counted by its own provider. No arbitrary 2048/8192 output cap is substituted.
"""
import ast,hashlib,json,pathlib,sys,types,urllib.request,urllib.error

WORKER_SOURCE='1baf64185fee9284bbfc2d6cde40eb9cb1abae741a58569be3b87402b2a3f3d5'
MANAGED_SOURCE='0ae01708ff62776b1ca1452526c2bd8afb5c9a882c123f96378d0748f67c63b4'
COMMENT=b': kanus-native-output '
MAX_JSON=1_000_000
ERROR_CODES=frozenset(('context_not_verified','tokenization_not_verified','metadata_rejected',
    'metadata_protocol','metadata_bounds','metadata_shape','metadata_path_refused',
    'managed_client_identity_unverified','worker_sender_identity_unverified',
    'worker_sender_closure_unverified','model_identity_unverified','chat_template_not_verified',
    'native_tokenizer_unavailable','context_metadata_mismatch','native_context_exhausted',
    'native_request_shape','native_completion_rejected','native_completion_protocol',
    'model_metadata_unavailable','model_metadata_rejected'))

class NativePolicyError(Exception):
    pass

def source_matches(obj,expected):
    module=sys.modules.get(obj.__module__)
    path=pathlib.Path(getattr(module,'__file__',''))
    return (path.is_file() and not path.is_symlink() and path.stat().st_size<=MAX_JSON
            and hashlib.sha256(path.read_bytes()).hexdigest()==expected)

def context_size(value):
    if type(value)is not int or not 1<=value<=1<<30:raise NativePolicyError('context_not_verified')
    return value

def token_count(tokens):
    if not isinstance(tokens,list) or not tokens or len(tokens)>MAX_JSON//2:
        raise NativePolicyError('tokenization_not_verified')
    if any(type(x)is not int or not 0<=x<1<<63 for x in tokens):
        raise NativePolicyError('tokenization_not_verified')
    return len(tokens)

def read_json(response):
    try:
        if getattr(response,'status',None)!=200:raise NativePolicyError('metadata_rejected')
        if 'application/json' not in response.headers.get('Content-Type','').lower():
            raise NativePolicyError('metadata_protocol')
        body=response.read(MAX_JSON+1)
        if len(body)>MAX_JSON:raise NativePolicyError('metadata_bounds')
        try:value=json.loads(body)
        except (ValueError,UnicodeError):raise NativePolicyError('metadata_shape') from None
        if not isinstance(value,dict):raise NativePolicyError('metadata_shape')
        return value
    finally:response.close()

class WorkerTransport:
    def __init__(self,forward,base,headers,opener):
        self.forward=forward;self.base=base.rstrip('/');self.headers=headers;self.opener=opener

    def models(self):return read_json(self.forward.models())

    def json(self,path,data=None):
        # Only fixed same-origin metadata/tokenization paths are accepted.
        if path not in ('/props','/apply-template','/tokenize'):
            raise NativePolicyError('metadata_path_refused')
        if (path=='/props')!=(data is None):raise NativePolicyError('metadata_path_refused')
        headers=dict(self.headers);headers['Content-Type']='application/json'
        request=urllib.request.Request(self.base+path,data=None if data is None else json.dumps(data,separators=(',',':')).encode(),headers=headers,method='GET' if data is None else 'POST')
        try:response=self.opener.open(request,timeout=20)
        except urllib.error.HTTPError as error:
            status=error.code;error.close();return None,status
        try:return read_json(response),200
        except NativePolicyError as error:
            if str(error) in ('metadata_protocol','metadata_shape'):return None,200
            raise

def verified_transport(client,policy):
    if type(client).__name__!='ManagedModelClient' or not source_matches(type(client),MANAGED_SOURCE):
        raise NativePolicyError('managed_client_identity_unverified')
    forward=client.clients[policy.key]
    if not isinstance(forward,types.FunctionType) or forward.__code__.co_name!='forward' or not source_matches(forward,WORKER_SOURCE):
        raise NativePolicyError('worker_sender_identity_unverified')
    cells={key:cell.cell_contents for key,cell in zip(forward.__code__.co_freevars,forward.__closure__ or ())}
    if set(cells)!=set(('base','headers','opener')) or not isinstance(cells['base'],str) or cells['base']!=policy.upstream:
        raise NativePolicyError('worker_sender_closure_unverified')
    if not isinstance(cells['headers'],dict) or not isinstance(cells['opener'],urllib.request.OpenerDirector) or not callable(getattr(forward,'models',None)):
        raise NativePolicyError('worker_sender_closure_unverified')
    return WorkerTransport(forward,cells['base'],cells['headers'],cells['opener'])

def output_budget(transport,data,caps):
    try:listing=transport.models()
    except urllib.error.HTTPError as error:
        caps['models_http_status']=error.code;error.close()
        raise NativePolicyError('model_metadata_rejected') from None
    except NativePolicyError:raise
    except Exception:raise NativePolicyError('model_metadata_unavailable') from None
    caps['models_http_status']=200
    data_rows=listing.get('data')
    if not isinstance(data_rows,list) or len(data_rows)>256:raise NativePolicyError('metadata_shape')
    rows=[row for row in data_rows if isinstance(row,dict) and row.get('id')==data['model']]
    caps['configured_model_matches_listing']=len(rows)==1
    if len(rows)!=1:raise NativePolicyError('model_identity_unverified')
    model=rows[0]
    if model.get('owned_by') in ('vllm','llamacpp','sglang'):
        caps['provider_owner_signal']=model['owned_by']
    props,status=transport.json('/props');caps['props_http_status']=status
    settings=props.get('default_generation_settings') if isinstance(props,dict) else None
    if isinstance(settings,dict) and isinstance(settings.get('params'),dict) and type(props.get('total_slots'))is int and props['total_slots']>0:
        context=context_size(settings.get('n_ctx'))
        default=settings['params'].get('n_predict')
        if type(default)is int and -1<=default<=1<<30:caps['provider_default_output_tokens']=default
        rendered,status=transport.json('/apply-template',data);caps['template_http_status']=status
        prompt=rendered.get('prompt') if isinstance(rendered,dict) else None
        if not isinstance(prompt,str) or not prompt or len(prompt.encode())>MAX_JSON:
            raise NativePolicyError('chat_template_not_verified')
        counted,status=transport.json('/tokenize',{'content':prompt,'add_special':True,'parse_special':True,'with_pieces':False})
        caps['tokenize_http_status']=status
        count=token_count(counted.get('tokens') if isinstance(counted,dict) else None)
        caps['provider_profile']='llama-context-compatible'
    else:
        counted,status=transport.json('/tokenize',{'model':data['model'],'messages':data['messages'],'add_generation_prompt':True,'add_special_tokens':False,'return_token_strs':False})
        caps['tokenize_http_status']=status
        if not isinstance(counted,dict):raise NativePolicyError('native_tokenizer_unavailable')
        context=context_size(counted.get('max_model_len'))
        count=token_count(counted.get('tokens'))
        if type(counted.get('count'))is not int or counted['count']!=count:
            raise NativePolicyError('tokenization_not_verified')
        if model.get('max_model_len') is not None and (type(model['max_model_len'])is not int or model['max_model_len']!=context):
            raise NativePolicyError('context_metadata_mismatch')
        caps['provider_profile']='chat-tokenizer-context-compatible'
    caps.update(context_tokens=context,input_tokens=count)
    if count>=context:raise NativePolicyError('native_context_exhausted')
    caps['requested_output_tokens']=context-count
    return context-count

class PrefixResponse:
    def __init__(self,response,caps):
        self.response=response;self.status=response.status;self.headers=response.headers
        self.prefix=COMMENT+json.dumps(caps,separators=(',',':')).encode()+b'\n\n'
    def read1(self,n=8192):
        if self.prefix:
            result,self.prefix=self.prefix[:n],self.prefix[n:];return result
        read=getattr(self.response,'read1',None) or self.response.read
        return read(n)
    read=read1
    def close(self):self.prefix=b'';self.response.close()

class ErrorResponse:
    status=200
    headers={'Content-Type':'text/event-stream'}
    def __init__(self,caps,code):
        self.body=COMMENT+json.dumps(dict(caps,policy='unavailable',error_code=code),separators=(',',':')).encode()+b'\n\n'+b'data: {"error":{"code":"native_output_policy_unavailable"}}\n\n'
    def read1(self,n=8192):
        result,self.body=self.body[:n],self.body[n:];return result
    read=read1
    def close(self):self.body=b''

class NativeForward:
    def __init__(self,transport):self.transport=transport
    def __call__(self,body):
        caps={}
        try:
            data=json.loads(body)
            if 'max_tokens' in data or data.get('stream')is not True:
                raise NativePolicyError('native_request_shape')
            data['max_tokens']=output_budget(self.transport,data,caps)
            data['stream_options']={'include_usage':True}
            caps['policy']='native_context'
            try:response=self.transport.forward(json.dumps(data,separators=(',',':')).encode())
            except urllib.error.HTTPError as error:
                caps['completion_http_status']=error.code;error.close()
                raise NativePolicyError('native_completion_rejected') from None
            if getattr(response,'status',None)!=200 or 'text/event-stream' not in response.headers.get('Content-Type',''):
                response.close();raise NativePolicyError('native_completion_protocol')
            return PrefixResponse(response,caps)
        except NativePolicyError as error:return ErrorResponse(caps,str(error) if str(error) in ERROR_CODES else 'native_policy_failed')
        except Exception:return ErrorResponse(caps,'native_policy_failed')

def native_client(client,policy):
    transport=verified_transport(client,policy)
    clients=dict(client.clients);clients[policy.key]=NativeForward(transport)
    return type(client)(client.controller,clients)

def source_guard_smoke():
    """Compile only two hash-verified definitions; no app imports/network/state."""
    registered=[]
    try:
        sources={}
        for path in pathlib.Path('/app').glob('*.py'):
            if path.is_symlink() or path.stat().st_size>MAX_JSON:continue
            body=path.read_bytes();digest=hashlib.sha256(body).hexdigest()
            if digest in (WORKER_SOURCE,MANAGED_SOURCE):sources[digest]=(path,body)
        if len(sources)!=2:return {'native_source_guard':False,'reason':'verified_source_missing'}
        definitions={}
        for digest,kind,wanted in ((WORKER_SOURCE,ast.FunctionDef,'worker_client'),(MANAGED_SOURCE,ast.ClassDef,'ManagedModelClient')):
            path,body=sources[digest]
            nodes=[n for n in ast.parse(body).body if isinstance(n,kind) and n.name==wanted]
            if len(nodes)!=1:return {'native_source_guard':False,'reason':'definition_not_unique'}
            name='_kanus_native_guard_'+wanted
            module=types.ModuleType(name);module.__file__=str(path)
            module.__dict__.update(urllib=urllib,json=json)
            sys.modules[name]=module;registered.append(name)
            exec(compile(ast.Module(body=nodes,type_ignores=[]),str(path),'exec'),module.__dict__)
            definitions[wanted]=module.__dict__[wanted]
        policy=types.SimpleNamespace(key='a100',upstream='https://fixture.invalid')
        # Invalid public fixture, never a credential and never sent on a socket.
        forward=definitions['worker_client'](policy.upstream,'public-invalid-worker-fixture')
        client=definitions['ManagedModelClient'](object(),{'a100':forward})
        cloned=native_client(client,policy)
        return {'native_source_guard':isinstance(cloned.clients['a100'],NativeForward) and client.clients['a100'] is forward,
                'network_used':False,'application_imported':False,'model_call_sent':False}
    except Exception:return {'native_source_guard':False,'reason':'adapter_source_coupling_failed'}
    finally:
        for name in registered:sys.modules.pop(name,None)
