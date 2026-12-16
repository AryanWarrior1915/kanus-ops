"""Structured completion/recovery acceptance, without claiming token-ceiling removal."""
import argparse,json,pathlib,sys,time,urllib.request,urllib.error
from vps_install import Guard,OPENER,get,owner_credential
from vps_output_runtime_upgrade import policy_origin
from native_output_probe import measure_stream,ROW_TEXT,LARGE_MARKER

ROOT=pathlib.Path(__file__).resolve().parent
AUTHORITY='https://api.kanus.org'
MODEL='deepseek-v4.1-flash'
SMALL_MARKER='KANUS_OUTPUT_RECOVERY_OK'
COMMENT=b': kanus-output-recovery '
BOUNDED_ROWS=300
ERRORS=('provider_http','provider_protocol','stream_bounds','stream_shape','provider_error','missing_finish','unsupported_finish','missing_done','empty_result','content_bounds','input_bounds','anchor_mismatch','no_progress','call_bounds','recovery_failed')

def project_policy(value):
    if not isinstance(value,dict):return {}
    result={}
    if value.get('policy')=='provider_default_continuation':result['policy']=value['policy']
    if value.get('state')in ('running','continuing','completed','failed'):result['state']=value['state']
    if value.get('anchor_protocol')=='json_header':result['anchor_protocol']='json_header'
    if value.get('history_policy')=='generated_tail':result['history_policy']='generated_tail'
    if value.get('anchor_failure_detail')in ('header_bounds','duplicate_header_field','invalid_header_json','unexpected_header_fields','anchor_value_mismatch','header_missing_or_incomplete'):result['anchor_failure_detail']=value['anchor_failure_detail']
    for key in ('provider_calls','length_finishes','anchors_verified','content_bytes','aggregate_provider_completion_tokens','generated_history_window_bytes','max_generated_history_bytes','max_request_body_bytes'):
        n=value.get(key)
        if type(n)is int and 0<=n<=1<<30:result[key]=n
    for key in ('per_request_token_limit_removed','all_provider_usage_reported','original_messages_preserved'):
        if type(value.get(key))is bool:result[key]=value[key]
    if value.get('error_code')in ERRORS:result['error_code']=value['error_code']
    return result

class ObservePolicy:
    def __init__(self,response):self.response=response;self.policy={}
    def readline(self,n):
        raw=self.response.readline(n)
        if raw.startswith(COMMENT):self.policy=project_policy(json.loads(raw[len(COMMENT):]))
        return raw

def read_stream(response,large=False):
    observer=ObservePolicy(response)
    value=measure_stream(observer,large,SMALL_MARKER,'OUTPUT_RECOVERY_PENDING',expected_rows=BOUNDED_ROWS,max_elapsed_seconds=1820);policy=observer.policy
    calls=policy.get('provider_calls');anchors=policy.get('anchors_verified');limited=policy.get('length_finishes')
    consistent=(policy.get('policy')=='provider_default_continuation' and policy.get('state')=='completed'
                and policy.get('anchor_protocol')=='json_header'
                and policy.get('history_policy')=='generated_tail' and policy.get('original_messages_preserved')is True
                and policy.get('generated_history_window_bytes')==4096
                and type(policy.get('max_generated_history_bytes'))is int and 0<=policy['max_generated_history_bytes']<=4096
                and type(calls)is int and 1<=calls<=16 and anchors==calls-1 and limited==calls-1
                and policy.get('content_bytes')==value['content_bytes']
                and policy.get('per_request_token_limit_removed')is False)
    if type(calls)is int and calls>1:consistent=consistent and policy.get('max_generated_history_bytes',0)>0
    if policy.get('all_provider_usage_reported')is True:
        consistent=consistent and policy.get('aggregate_provider_completion_tokens')==value['reported_completion_tokens'] and value['usage_counters_agree']
    elif policy.get('all_provider_usage_reported')is False:
        consistent=consistent and 'aggregate_provider_completion_tokens' not in policy and value['reported_completion_tokens']is None
    else:consistent=False
    passed=(value['done'] and value['finish_reason']=='stop' and not value['provider_error']
            and value['structured_result_verified'] and consistent)
    status='PASS' if passed else 'FAIL'
    exercised=bool(consistent and calls>1)
    if large and passed and not exercised:status='PARTIAL'
    for key in ('native_policy','acceptance_completion_tokens_exclusive_floor'):value.pop(key,None)
    value.update(candidate_small_output=status if not large else 'NOT APPLICABLE',
                 bounded_output_recovery=status if large else 'NOT TESTED',output_recovery=policy,
                 dataset_rows_requested=BOUNDED_ROWS if large else None,stress400_retest=status if large and BOUNDED_ROWS==400 else 'NOT TESTED',
                 recovery_exercised=exercised,per_request_token_limit_removed='NOT VERIFIED')
    return value

START_REASONS={'provider_capacity_unavailable','provider_quota_exceeded','provider_permission_denied','provider_start_failed','provider_operation_unverified','provider_operation_read_failed','provider_start_pending','provider_intent_changed','provider_state_unavailable','request_canceled','startup_deadline_elapsed','owner_authority_check_failed'}

def admission_failure(error,large):
    reason=None
    try:
        body=error.read(16385)
        if len(body)<=16384:
            value=json.loads(body)
            if isinstance(value,dict) and value.get('error')=='managed_request_not_admitted' and value.get('reason')in START_REASONS:reason=value['reason']
    except Exception:pass
    finally:error.close()
    return {'model_http_status':error.code,'managed_failure_reason':reason,'bounded_output_recovery':'FAIL' if large else 'NOT TESTED','candidate_small_output':'NOT APPLICABLE' if large else 'FAIL','stress400_retest':'FAIL' if large and BOUNDED_ROWS==400 else 'NOT TESTED','dataset_rows_requested':BOUNDED_ROWS if large else None,'done':False,'finish_reason':None,'content_bytes':0,'provider_error':True,'structured_result_verified':False,'recovery_exercised':False,'native_windows':'NOT TESTED','browser_gui':'NOT TESTED','scope':'HTTP admission rejection; no SSE completion received'}

def probe(credential,candidate=None,large=False):
    manifest=json.loads((ROOT/'config-vps-manifest.json').read_text());source=manifest['cloud_source_sha256']
    origin=policy_origin(candidate or ('https://kanus-go-'+source[:10]+'---us-commerce-iqhblf63dq-ez.a.run.app'),source)
    if candidate:base=origin+'/kanus-go'
    else:
        status,headers,body=get(AUTHORITY+'/healthz?output_recovery='+str(time.monotonic_ns()))
        if status!=200 or body.strip()!=b'ok' or headers.get('X-KANUS-Managed-Origin')!=origin:raise Guard('recovery_public_origin_not_verified')
        base=AUTHORITY
    prompt=('Return only one complete JSON object, without Markdown or abbreviations. Exact top-level fields: marker and rows. marker must be '+LARGE_MARKER+'. rows must contain exactly '+str(BOUNDED_ROWS)+' objects in order, n=1 through '+str(BOUNDED_ROWS)+', each with exactly n (integer) and text (string). Every text must equal this JSON string: '+json.dumps(ROW_TEXT)+'. Write every row in full. Do not skip, summarize or use ellipses.') if large else 'Yanıtın yalnız '+SMALL_MARKER+' olsun.'
    body=json.dumps({'model':MODEL,'stream':True,'max_tokens':8192,'temperature':0,'messages':[{'role':'user','content':prompt}]}).encode()
    request=urllib.request.Request(base+'/v1/chat/completions',data=body,method='POST',headers={'Authorization':'Bearer '+credential,'Content-Type':'application/json','X-KANUS-Output-Policy':'model-default'})
    print('OUTPUT_RECOVERY_RUNNING: '+('bounded '+str(BOUNDED_ROWS)+'-row response; previous 200-row proof was PARTIAL and stress400 remains open' if large else 'small preflight')+'; one authorized lease may start existing ds-a100',flush=True)
    try:
        with OPENER.open(request,timeout=1850) as response:
            if response.status!=200 or 'text/event-stream' not in response.headers.get('Content-Type','') or response.headers.get('X-KANUS-Output-Policy')!='model-default':raise Guard('recovery_stream_protocol')
            result=read_stream(response,large)
    except urllib.error.HTTPError as error:
        result=admission_failure(error,large)
        print(json.dumps(result,indent=2),flush=True)
        return result
    result['scope']='Owner-authorized '+('isolated candidate' if candidate else 'public HTTPS')+' -> observed provider-default continuation; acceptance fields report actual completion'
    print(json.dumps(result,indent=2),flush=True);return result

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--candidate-origin');parser.add_argument('--large',action='store_true');args=parser.parse_args();credential=''
    try:
        credential=owner_credential();result=probe(credential,args.candidate_origin,args.large)
        if result['bounded_output_recovery' if args.large else 'candidate_small_output']!='PASS':raise SystemExit(1)
    except Guard as error:raise SystemExit('OUTPUT_RECOVERY_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:raise SystemExit('OUTPUT_RECOVERY_BLOCKED: interrupted') from None
    except Exception:raise SystemExit('OUTPUT_RECOVERY_BLOCKED: private_details_suppressed') from None
    finally:credential=''
