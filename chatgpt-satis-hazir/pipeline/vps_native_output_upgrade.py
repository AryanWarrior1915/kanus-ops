"""Native candidate generation must pass before any public route change."""
import argparse,hashlib,json,os,pathlib,sys,time
import vps_output_runtime_upgrade as upgrade
from vps_install import Guard,get,owner_credential,unit_bytes
from native_output_probe import probe

def configure():
    upgrade.APP=pathlib.Path('/opt/kanus-model-native-output')
    upgrade.UNIT=pathlib.Path('/etc/systemd/system/kanus-model-native-output.service')
    upgrade.SERVICE='kanus-model-native-output.service'
    upgrade.OLD_ORIGIN='https://kanus-go-5849163dd0---us-commerce-iqhblf63dq-ez.a.run.app'
    upgrade.OLD_BINARY=pathlib.Path('/opt/kanus-model-output/kanus-model-pipeline')
    upgrade.OLD_SHA='e37750a434dd3515f14673394e00ee463a3766c262c7d00b846d46b6dd8c6a4e'
    upgrade.OLD_SERVICE='kanus-model-output.service';upgrade.OLD_PORT=8794;upgrade.PORT=8795

def existing_connection_guard():
    if upgrade.APP.exists() or upgrade.UNIT.exists():raise Guard('native_transport_exists_check_before_retry')
    binary=upgrade.OLD_BINARY.read_bytes()
    if hashlib.sha256(binary).hexdigest()!=upgrade.OLD_SHA:raise Guard('old_transport_binary_changed')
    upgrade.safe_existing_file(upgrade.OLD_BINARY,binary)
    old_unit=unit_bytes(upgrade.OLD_BINARY,upgrade.OLD_ORIGIN,upgrade.MODEL).replace(b'127.0.0.1:8791',b'127.0.0.1:8794')
    upgrade.safe_existing_file(pathlib.Path('/etc/systemd/system')/upgrade.OLD_SERVICE,old_unit)
    upgrade.verify_health('https://api.kanus.org',upgrade.OLD_ORIGIN)

def native_ready(value,source):
    return (upgrade.policy_ready(value,source) and value.get('native_output_policy_enabled')is True
            and value.get('native_adapter_verified')is True)

def require_terminal():
    if os.geteuid()!=0 or not sys.stdout.isatty() or os.uname().machine!='x86_64':
        raise Guard('existing_vps_root_linux_amd64_terminal_required')

def install(origin):
    require_terminal();existing_connection_guard()
    manifest=json.loads((upgrade.ROOT/'config-vps-manifest.json').read_text());source=manifest['cloud_source_sha256']
    origin=upgrade.policy_origin(origin,source)
    status,_,body=get(origin+'/kanus-go/ready')
    if status!=200 or not native_ready(json.loads(body),source):raise Guard('native_candidate_not_verified_or_busy')
    credential=owner_credential()
    try:
        result=probe(credential,candidate=origin)
        if result.get('native_preflight')!='PASS':raise Guard('native_preflight_failed_public_route_unchanged')
        result=probe(credential,candidate=origin,large=True)
        if result.get('large_output_acceptance')!='PASS':raise Guard('native_large_output_failed_public_route_unchanged')
    finally:credential=''
    # Allow the just-completed request to release its lease; no counter write.
    for attempt in range(30):
        status,_,body=get(origin+'/kanus-go/ready')
        if status==200 and native_ready(json.loads(body),source):break
        time.sleep(1)
    else:raise Guard('native_preflight_not_quiescent_public_route_unchanged')
    upgrade.install(origin)
    print(json.dumps({'native_candidate_preflight':'PASS','native_public_connection':'VERIFIED',
                      'large_output_acceptance':'PASS','large_output_scope':'isolated candidate before public route switch',
                      'native_windows':'NOT TESTED',
                      'original_services_stop_sent':False}),flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--managed-origin',required=True);args=parser.parse_args()
    try:configure();install(args.managed_origin)
    except Guard as error:raise SystemExit('NATIVE_VPS_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:raise SystemExit('NATIVE_VPS_BLOCKED: interrupted') from None
    except Exception:raise SystemExit('NATIVE_VPS_BLOCKED: private details suppressed') from None
