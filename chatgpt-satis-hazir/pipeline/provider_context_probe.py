"""Owner metadata and explicitly requested bounded model test; no raw output."""
import argparse,json,sys,time,urllib.request
from vps_install import Guard,OPENER,get,owner_credential

MODEL='deepseek-v4.1-flash'
ORIGIN='https://kanus-go-5849163dd0---us-commerce-iqhblf63dq-ez.a.run.app'
AUTHORITY='https://api.kanus.org'

def read_models(credential):
    status,_,body=get(AUTHORITY+'/v1/models',credential)
    if status!=200:raise Guard('provider_metadata_route_rejected')
    listing=json.loads(body);result=[]
    for item in listing.get('data',[]):
        if not isinstance(item,dict) or item.get('id')!=MODEL:continue
        row={'id':MODEL,'status':item.get('status',{}).get('value','unknown')}
        if row['status'] not in ('loaded','loading','unloaded'):row['status']='unknown'
        value=item.get('provider_max_model_len')
        if type(value)is int and 0<value<=1<<30:row['provider_max_model_len']=value
        if item.get('provider_owner_signal')=='vllm':row['provider_owner_signal']='vllm'
        result.append(row)
    if not result:raise Guard('expected_model_not_in_metadata')
    return result

def stream_summary(response,deadline):
    output=[];output_bytes=0;wire=0;finish=None;done=False;note=time.monotonic()
    for raw in iter(lambda:response.readline(65537),b''):
        wire+=len(raw)
        if len(raw)>65536 or wire>2<<20 or time.monotonic()>deadline:raise Guard('model_probe_bounds')
        if time.monotonic()-note>=10:
            print('MODEL_POLICY_PENDING: server stream active; completion not yet verified',flush=True);note=time.monotonic()
        line=raw.decode('utf-8').strip()
        if not line.startswith('data:'):continue
        data=line[5:].strip()
        if data=='[DONE]':done=True;break
        frame=json.loads(data)
        if frame.get('error'):raise Guard('provider_stream_error')
        choices=frame.get('choices',[])
        if not isinstance(choices,list) or len(choices)>1:raise Guard('provider_stream_shape')
        for choice in choices:
            if choice.get('index',0)!=0:raise Guard('provider_stream_shape')
            text=choice.get('delta',{}).get('content') or ''
            if not isinstance(text,str):raise Guard('provider_stream_shape')
            if text:
                if finish is not None:raise Guard('provider_content_after_finish')
                output_bytes+=len(text.encode())
                if output_bytes>128<<10:raise Guard('model_output_bounds')
                output.append(text)
            if choice.get('finish_reason') is not None:
                value=choice['finish_reason'];finish=value if value in ('stop','length','content_filter') else 'unsupported'
    marker='KANUS_OUTPUT_POLICY_OK' in ''.join(output)
    success=done and finish=='stop' and marker
    return {'model_stream':'PASS' if success else 'FAIL','finish_reason':finish,'done':done,
            'expected_marker_present':marker,'content_bytes':output_bytes,
            'token_limit_removed':'NOT VERIFIED','native_windows':'NOT TESTED','project_creation':'NOT TESTED'}

def model_test(credential):
    payload={'model':MODEL,'stream':True,'max_tokens':8192,
             'messages':[{'role':'user','content':'Yanıtın yalnız KANUS_OUTPUT_POLICY_OK olsun.'}]}
    request=urllib.request.Request(AUTHORITY+'/v1/chat/completions',data=json.dumps(payload).encode(),method='POST',
                                  headers={'Authorization':'Bearer '+credential,'Content-Type':'application/json','X-KANUS-Output-Policy':'model-default'})
    print('MODEL_POLICY_RUNNING: authorized managed lease; existing ds-a100 may cold-start',flush=True)
    with OPENER.open(request,timeout=1250) as response:
        if response.status!=200 or 'text/event-stream' not in response.headers.get('Content-Type',''):
            raise Guard('model_stream_not_accepted')
        if response.headers.get('X-KANUS-Output-Policy')!='model-default':
            raise Guard('model_default_policy_not_acknowledged')
        result=stream_summary(response,time.monotonic()+1220)
    result['scope']='Public HTTPS -> owner authority -> managed lease -> actual provider SSE; small marker only'
    print(json.dumps(result),flush=True)
    return result['model_stream']=='PASS'

def run(request_model=False):
    status,headers,body=get(AUTHORITY+'/healthz?provider_context_probe='+str(time.monotonic_ns()))
    if status!=200 or body.strip()!=b'ok' or headers.get('X-KANUS-Managed-Origin')!=ORIGIN:
        raise Guard('expected_new_public_origin_not_verified')
    credential=owner_credential()
    try:
        before=read_models(credential)
        print(json.dumps({'provider_models_before':before,'model_call_sent':False}),flush=True)
        good=model_test(credential) if request_model else True
        after=read_models(credential)
        print(json.dumps({'provider_models_after':after,'model_call_sent':request_model,
                          'token_limit_removed':'NOT VERIFIED','project_creation':'NOT TESTED','native_windows':'NOT TESTED'}),flush=True)
        return good
    finally:credential=''

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--request-model',action='store_true');args=parser.parse_args()
    try:
        if not run(args.request_model):raise SystemExit(1)
    except Guard as error:raise SystemExit('PROVIDER_MODEL_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:raise SystemExit('PROVIDER_MODEL_BLOCKED: interrupted') from None
    except Exception:raise SystemExit('PROVIDER_MODEL_BLOCKED: private details suppressed') from None
