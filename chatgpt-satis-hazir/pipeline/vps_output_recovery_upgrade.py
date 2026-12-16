"""Recovery acceptance before any route change; original services remain running."""
import argparse,json,pathlib,time
import vps_output_runtime_upgrade as upgrade
from vps_native_output_upgrade import require_terminal,existing_connection_guard
from vps_install import Guard,get,owner_credential
import output_recovery_probe as acceptance
from output_recovery_probe import probe

def configure():
    upgrade.APP=pathlib.Path('/opt/kanus-model-recovery')
    upgrade.UNIT=pathlib.Path('/etc/systemd/system/kanus-model-recovery.service')
    upgrade.SERVICE='kanus-model-recovery.service'
    upgrade.OLD_ORIGIN='https://kanus-go-5849163dd0---us-commerce-iqhblf63dq-ez.a.run.app'
    upgrade.OLD_BINARY=pathlib.Path('/opt/kanus-model-output/kanus-model-pipeline')
    upgrade.OLD_SHA='e37750a434dd3515f14673394e00ee463a3766c262c7d00b846d46b6dd8c6a4e'
    upgrade.OLD_SERVICE='kanus-model-output.service';upgrade.OLD_PORT=8794;upgrade.PORT=8795

def recovery_ready(value,source,request_window=False,disable_daily_starts=False,provider_start_guard=False):
    return (upgrade.policy_ready(value,source) and value.get('output_recovery_enabled')is True
            and value.get('output_recovery_adapter_verified')is True
            and value.get('native_output_policy_enabled')is not True
            and (not provider_start_guard or value.get('provider_start_guard_verified')is True)
            and (not disable_daily_starts or value.get('daily_starts_enforced')is False)
            and (not request_window or (value.get('request_window_seconds')==1200 and value.get('request_window_verified')is True)))

def install(origin,retest_small=True,rows=None):
    if rows is not None and (type(rows)is not int or rows not in (200,300,400)):
        raise Guard('acceptance_rows_invalid')
    previous=acceptance.BOUNDED_ROWS
    if rows is not None:acceptance.BOUNDED_ROWS=rows
    try:return install_selected(origin,retest_small)
    finally:acceptance.BOUNDED_ROWS=previous

def install_selected(origin,retest_small=True):
    require_terminal();existing_connection_guard()
    manifest=json.loads((upgrade.ROOT/'config-vps-manifest.json').read_text());source=manifest['cloud_source_sha256']
    origin=upgrade.policy_origin(origin,source)
    long_window=manifest.get('request_window_seconds')==1200
    no_start_cap=manifest.get('daily_starts_enforced',True)is False
    start_guard=manifest.get('provider_start_guard')is True
    status,_,body=get(origin+'/kanus-go/ready')
    if status!=200 or not recovery_ready(json.loads(body),source,long_window,no_start_cap,start_guard):raise Guard('recovery_candidate_not_verified_or_busy')
    credential=owner_credential()
    try:
        if start_guard:
            status,_,body=get(origin+'/kanus-go/v1/resources/start-status',credential)
            value=json.loads(body) if len(body)<=65536 else {}
            if not isinstance(value,dict):value={}
            if status!=200:
                code=value.get('reason')
                print(json.dumps({'provider_start_read_http_status':status,'safe_failure_reason':code if code in acceptance.START_REASONS else None,'model_request_sent':False}),flush=True)
            if status!=200 or value.get('read_verified')is not True or value.get('state_write_sent')is not False or value.get('provider_action_sent')is not False:
                raise Guard('provider_start_status_read_not_verified_no_model_request')
            public={k:value.get(k) for k in ('read_verified','state_write_sent','provider_action_sent','recovery_eligible') if type(value.get(k))is bool}
            if value.get('state')in ('none','failed','pending','succeeded'):public['state']=value['state']
            if value.get('provider_vm_state')in ('TERMINATED','RUNNING','STOPPING','PROVISIONING','STAGING'):public['provider_vm_state']=value['provider_vm_state']
            if value.get('provider_failure_code')in ('provider_capacity_unavailable','provider_quota_exceeded','provider_permission_denied','provider_start_failed'):public['provider_failure_code']=value['provider_failure_code']
            for key in ('active_resource_leases','boot_seconds','request_seconds'):
                n=value.get(key)
                if type(n)is int and 0<=n<=86400:public[key]=n
            print(json.dumps({'provider_start_preflight':public,'model_request_sent':False}),flush=True)
            if value.get('state')not in ('none','failed','pending','succeeded'):raise Guard('provider_start_status_shape_no_model_request')
            if value.get('state')=='pending' or (value.get('state')in ('failed','succeeded') and not value.get('recovery_eligible') and value.get('provider_vm_state')!='RUNNING'):
                raise Guard('provider_intent_unresolved_no_model_request')
        if retest_small:
            small=probe(credential,candidate=origin)
            if small.get('candidate_small_output')!='PASS':raise Guard('recovery_small_failed_public_route_unchanged')
        else:print('SMALL_MARKER_RETEST: NOT RETESTED; full structured recovery preflight remains mandatory',flush=True)
        large=probe(credential,candidate=origin,large=True)
        if large.get('bounded_output_recovery')!='PASS':raise Guard('recovery_bounded_failed_public_route_unchanged')
    finally:credential=''
    for _ in range(30):
        status,_,body=get(origin+'/kanus-go/ready')
        if status==200 and recovery_ready(json.loads(body),source,long_window,no_start_cap,start_guard):break
        time.sleep(1)
    else:raise Guard('recovery_not_quiescent_public_route_unchanged')
    upgrade.install(origin)
    print(json.dumps({'output_recovery_preflight':'PASS','bounded_output_recovery':'PASS','dataset_rows_requested':acceptance.BOUNDED_ROWS,'small_marker_retest':'PERFORMED' if retest_small else 'NOT RETESTED','stress400_retest':'PASS' if acceptance.BOUNDED_ROWS==400 else 'NOT TESTED','public_recovery_connection':'VERIFIED',
                      'per_request_token_limit_removed':'NOT VERIFIED','native_windows':'NOT TESTED',
                      'original_services_stop_sent':False}),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--managed-origin',required=True);parser.add_argument('--acceptance-only',action='store_true');parser.add_argument('--rows',type=int,choices=(200,300,400),default=300);args=parser.parse_args()
    try:configure();install(args.managed_origin,retest_small=not args.acceptance_only,rows=args.rows)
    except Guard as error:raise SystemExit('RECOVERY_VPS_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:raise SystemExit('RECOVERY_VPS_BLOCKED: interrupted') from None
    except Exception:raise SystemExit('RECOVERY_VPS_BLOCKED: private_details_suppressed') from None
