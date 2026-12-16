"""Native-policy preflight and large-output proof; no raw content/credentials logged."""
import argparse,json,math,pathlib,sys,time,urllib.request
from vps_install import Guard,OPENER,get,owner_credential
from vps_output_runtime_upgrade import policy_origin
try:from provider_native_output import COMMENT,ERROR_CODES
except ModuleNotFoundError:from cloud.provider_native_output import COMMENT,ERROR_CODES

ROOT=pathlib.Path(__file__).resolve().parent
AUTHORITY='https://api.kanus.org'
MODEL='deepseek-v4.1-flash'
SMALL_MARKER='KANUS_NATIVE_OUTPUT_OK'
LARGE_MARKER='KANUS_NATIVE_LONG_OK'
ROW_TEXT='alpha beta gamma delta epsilon zeta eta theta iota kappa lambda sigma'
ROWS=400
ACCEPTANCE_TOKEN_FLOOR=8192  # Test threshold only; never a provider output budget.

def policy_projection(value):
    if not isinstance(value,dict):return None
    result={}
    if value.get('policy')in ('native_context','unavailable'):result['policy']=value['policy']
    if value.get('provider_profile')in ('llama-context-compatible','chat-tokenizer-context-compatible'):result['provider_profile']=value['provider_profile']
    if value.get('provider_owner_signal')in ('vllm','llamacpp','sglang'):result['provider_owner_signal']=value['provider_owner_signal']
    for key in ('context_tokens','input_tokens','requested_output_tokens'):
        n=value.get(key)
        if type(n)is int and 0<n<=1<<30:result[key]=n
    n=value.get('provider_default_output_tokens')
    if type(n)is int and -1<=n<=1<<30:result['provider_default_output_tokens']=n
    if type(value.get('configured_model_matches_listing'))is bool:result['configured_model_matches_listing']=value['configured_model_matches_listing']
    for key in ('models_http_status','props_http_status','template_http_status','tokenize_http_status','completion_http_status'):
        n=value.get(key)
        if type(n)is int and 100<=n<=599:result[key]=n
    code=value.get('error_code')
    if type(code)is str and (code in ERROR_CODES or code=='native_policy_failed'):result['error_code']=code
    return result

def native_geometry(policy):
    return (isinstance(policy,dict) and policy.get('policy')=='native_context'
            and policy.get('provider_profile')in ('llama-context-compatible','chat-tokenizer-context-compatible')
            and all(type(policy.get(k))is int and policy[k]>0 for k in ('context_tokens','input_tokens','requested_output_tokens'))
            and policy['input_tokens']+policy['requested_output_tokens']==policy['context_tokens'])

def validate_rows(content,expected_rows=ROWS):
    try:value=json.loads(content)
    except (ValueError,UnicodeError):return False
    if not isinstance(value,dict) or set(value)!=set(('marker','rows')) or value['marker']!=LARGE_MARKER:return False
    rows=value['rows']
    return (isinstance(rows,list) and len(rows)==expected_rows and all(
        isinstance(row,dict) and set(row)==set(('n','text')) and type(row['n'])is int
        and row['n']==index and row['text']==ROW_TEXT for index,row in enumerate(rows,1)))

def resource_window_projection(value):
    if not isinstance(value, dict):return {}
    return {k:n for k,n in value.items() if k in ('created_unix','ready_at_unix','deadline_unix','observed_at_unix','request_window_seconds') and type(n) in (int,float) and math.isfinite(n) and 0<=n<=1e12}

def lifecycle_projection(value):
    if not isinstance(value,dict):return {}
    result={}
    if value.get('phase') in ('created','admitted','preparing','ready','failed'):result['phase']=value['phase']
    if value.get('failure_stage') in ('admission','preparing','heartbeat'):result['failure_stage']=value['failure_stage']
    for key in ('admitted_at_unix','preparing_at_unix','ready_observed_at_unix','failed_at_unix','boot_limit_seconds','request_limit_seconds','heartbeat_lease_seconds'):
        n=value.get(key)
        if type(n) in (int,float) and math.isfinite(n) and 0<=n<=1e12:result[key]=n
    return result

def measure_stream(response,large=False,expected_marker=SMALL_MARKER,pending_label='NATIVE_MODEL_PENDING',expected_rows=ROWS,max_elapsed_seconds=1220):
    started=time.monotonic();last=started;output=[];size=0;wire=0;finish=None;done=False;error=False;policy=None;usage=None;timings=None;failure=None;window={};lifecycle={}
    for raw in iter(lambda:response.readline(65537),b''):
        wire+=len(raw)
        if len(raw)>65536 or wire>2<<20 or time.monotonic()-started>max_elapsed_seconds:raise Guard('native_stream_bounds')
        if time.monotonic()-last>=10:
            print(pending_label+': stream active; acceptance not yet verified',flush=True);last=time.monotonic()
        if raw.startswith(b': kanus-resource-window '):
            window=resource_window_projection(json.loads(raw[len(b': kanus-resource-window '):]));continue
        if raw.startswith(COMMENT):
            policy=policy_projection(json.loads(raw[len(COMMENT):]));continue
        line=raw.decode('utf-8').strip()
        if not line.startswith('data:'):continue
        data=line[5:].strip()
        if data=='[DONE]':done=True;break
        frame=json.loads(data)
        if not isinstance(frame,dict):raise Guard('native_stream_shape')
        if frame.get('error'):
            error=True
            detail=frame['error']
            if isinstance(detail,dict) and detail.get('code')=='managed_request_failed':
                reason=detail.get('reason')
                if reason in ('owner_authority_check_failed','request_deadline_elapsed','upstream_or_lease_failure','startup_deadline_elapsed','request_lease_expired','watchdog_unavailable','daily_starts_exhausted','uptime_window_insufficient','provider_instance_identity_mismatch','worker_management_unverified','request_canceled','provider_http_503','provider_http_403','provider_http_429','provider_transport_timeout','preparation_failed','lifecycle_failed','provider_capacity_unavailable','provider_quota_exceeded','provider_permission_denied','provider_start_failed','provider_operation_unverified','provider_operation_read_failed','provider_start_pending','provider_intent_changed','provider_state_unavailable'):failure=reason
                window=resource_window_projection(detail.get('resource_window')) or window
                lifecycle=lifecycle_projection(detail.get('lifecycle'))
        value=frame.get('usage',{})
        n=value.get('completion_tokens') if isinstance(value,dict) else None
        if type(n)is int and 0<=n<=1<<30:usage=max(usage or 0,n)
        value=frame.get('timings',{})
        n=value.get('predicted_n') if isinstance(value,dict) else None
        if type(n)is int and 0<=n<=1<<30:timings=max(timings or 0,n)
        choices=frame.get('choices',[])
        if not isinstance(choices,list) or len(choices)>1:raise Guard('native_stream_shape')
        for choice in choices:
            if choice.get('index',0)!=0:raise Guard('native_stream_shape')
            text=choice.get('delta',{}).get('content') or ''
            if not isinstance(text,str) or (finish is not None and text):raise Guard('native_stream_shape')
            size+=len(text.encode())
            if size>128<<10:raise Guard('native_output_bounds')
            output.append(text)
            value=choice.get('finish_reason')
            if value is not None:finish=value if value in ('stop','length','content_filter') else 'unsupported'
    content=''.join(output)
    structure=validate_rows(content,expected_rows) if large else expected_marker in content
    agreed=usage is None or timings is None or usage==timings
    observed=usage if usage is not None else timings
    return {'managed_failure_reason':failure,'resource_window':window,'lifecycle':lifecycle,'observed_stream_seconds':round(time.monotonic()-started,3),'native_policy':policy,'finish_reason':finish,'done':done,'provider_error':error,
            'structured_result_verified':structure,'content_bytes':size,
            'reported_completion_tokens':observed,'usage_counter_source':'usage.completion_tokens' if usage is not None else 'timings.predicted_n' if timings is not None else 'NOT REPORTED',
            'usage_counters_agree':agreed,'token_count_estimated_from_bytes':False,
            'acceptance_completion_tokens_exclusive_floor':ACCEPTANCE_TOKEN_FLOOR if large else None,
            'native_windows':'NOT TESTED','browser_gui':'NOT TESTED','gpu_provider_identity':'PENDING_CLOUD_READ_ONLY_CORROBORATION'}

def read_stream(response,large=False):
    result=measure_stream(response,large)
    passed=(result['done'] and result['finish_reason']=='stop' and not result['provider_error']
            and native_geometry(result['native_policy']) and result['structured_result_verified'])
    status='PASS' if passed else 'FAIL'
    if large and passed and (result['reported_completion_tokens']is None or not result['usage_counters_agree']):status='PARTIAL'
    elif large and passed and result['reported_completion_tokens']<=ACCEPTANCE_TOKEN_FLOOR:status='FAIL'
    result.update(native_preflight=status if not large else 'NOT APPLICABLE',large_output_acceptance=status if large else 'NOT TESTED')
    return result

def probe(credential,candidate=None,large=False):
    manifest=json.loads((ROOT/'config-vps-manifest.json').read_text());source=manifest['cloud_source_sha256']
    origin=policy_origin(candidate or ('https://kanus-go-'+source[:10]+'---us-commerce-iqhblf63dq-ez.a.run.app'),source)
    if candidate:
        base=origin+'/kanus-go'
    else:
        status,headers,body=get(AUTHORITY+'/healthz?native_probe='+str(time.monotonic_ns()))
        if status!=200 or body.strip()!=b'ok' or headers.get('X-KANUS-Managed-Origin')!=origin:raise Guard('native_public_origin_not_verified')
        base=AUTHORITY
    prompt=('Return only one complete JSON object, without Markdown or abbreviations. Exact top-level fields: marker and rows. marker must be '+LARGE_MARKER+'. rows must contain exactly '+str(ROWS)+' objects in order, n=1 through '+str(ROWS)+', each with exactly n (integer) and text (string). Every text must equal this JSON string: '+json.dumps(ROW_TEXT)+'. Write every row in full. Do not skip, summarize or use ellipses.') if large else 'Yanıtın yalnız '+SMALL_MARKER+' olsun.'
    payload={'model':MODEL,'stream':True,'max_tokens':8192,'temperature':0,'messages':[{'role':'user','content':prompt}]}
    request=urllib.request.Request(base+'/v1/chat/completions',data=json.dumps(payload).encode(),method='POST',headers={'Authorization':'Bearer '+credential,'Content-Type':'application/json','X-KANUS-Output-Policy':'model-default'})
    print('NATIVE_MODEL_RUNNING: '+('large output' if large else 'candidate preflight')+'; authorized lease may start existing ds-a100',flush=True)
    with OPENER.open(request,timeout=1250) as response:
        if response.status!=200 or 'text/event-stream' not in response.headers.get('Content-Type','') or response.headers.get('X-KANUS-Output-Policy')!='model-default':raise Guard('native_stream_protocol')
        result=read_stream(response,large)
    result['scope']='Owner-authorized '+('direct isolated candidate' if candidate else 'public HTTPS ingress')+' -> observed native-policy SSE; completion is reported only by acceptance fields; no raw model content logged'
    print(json.dumps(result,indent=2),flush=True)
    return result

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--candidate-origin');parser.add_argument('--large',action='store_true');args=parser.parse_args()
    credential=''
    try:
        credential=owner_credential();result=probe(credential,args.candidate_origin,args.large)
        if result['large_output_acceptance' if args.large else 'native_preflight']!='PASS':raise SystemExit(1)
    except Guard as error:raise SystemExit('NATIVE_MODEL_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:raise SystemExit('NATIVE_MODEL_BLOCKED: interrupted') from None
    except Exception:raise SystemExit('NATIVE_MODEL_BLOCKED: private details suppressed') from None
    finally:credential=''
