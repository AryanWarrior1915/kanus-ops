"""Three-file Linux project proof only through the verified recovery origin."""
import json,sys,time
import panel_native_project_smoke as project
import panel_project_smoke as smoke
from vps_install import Guard,get
from vps_output_runtime_upgrade import ROOT,policy_origin

def run():
    source=json.loads((ROOT/'config-vps-manifest.json').read_text())['cloud_source_sha256']
    origin=policy_origin('https://kanus-go-'+source[:10]+'---us-commerce-iqhblf63dq-ez.a.run.app',source)
    status,headers,body=get(smoke.AUTHORITY+'/healthz?panel_recovery='+str(time.monotonic_ns()))
    if status!=200 or body.strip()!=b'ok' or headers.get('X-KANUS-Managed-Origin')!=origin:
        raise Guard('recovery_public_origin_not_verified_before_panel_request')
    project.MARKER='KANUS_OUTPUT_RECOVERY_PROJECT_OK'
    project.configure();smoke.run()

if __name__=='__main__':
    try:run()
    except Guard as error:raise SystemExit('PANEL_PROJECT_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:raise SystemExit('PANEL_PROJECT_BLOCKED: interrupted') from None
    except Exception:raise SystemExit('PANEL_PROJECT_BLOCKED: private_details_suppressed') from None
