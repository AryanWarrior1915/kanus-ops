"""Blue/green metadata/ack connection; no model or provider action here."""
import argparse,pathlib,sys
import vps_output_runtime_upgrade as upgrade

def configure():
    upgrade.APP=pathlib.Path('/opt/kanus-model-output')
    upgrade.UNIT=pathlib.Path('/etc/systemd/system/kanus-model-output.service')
    upgrade.SERVICE='kanus-model-output.service'
    upgrade.OLD_ORIGIN='https://kanus-go-1e2bb68566---us-commerce-iqhblf63dq-ez.a.run.app'
    upgrade.OLD_BINARY=pathlib.Path('/opt/kanus-model-config/kanus-model-pipeline')
    upgrade.OLD_SHA='e37750a434dd3515f14673394e00ee463a3766c262c7d00b846d46b6dd8c6a4e'
    upgrade.OLD_SERVICE='kanus-model-config.service'
    upgrade.OLD_PORT=8793
    upgrade.PORT=8794

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--managed-origin',required=True)
    args=parser.parse_args()
    try:
        configure();upgrade.install(args.managed_origin)
    except upgrade.Guard as error:
        raise SystemExit('PROVIDER_VPS_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:
        raise SystemExit('PROVIDER_VPS_BLOCKED: interrupted; check route status before retry') from None
    except Exception:
        raise SystemExit('PROVIDER_VPS_BLOCKED: private details suppressed') from None
