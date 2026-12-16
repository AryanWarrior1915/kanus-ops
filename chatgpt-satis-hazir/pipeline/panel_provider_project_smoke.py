"""Current published attachments build; small project, not a large-output proof."""
import sys
import panel_project_smoke as smoke

def configure():
    smoke.PACKAGE='https://kanus.org/downloads/US-panel-2026.11.06.12-attachments-linux-amd64-7107b16a32c7.tar.gz'
    smoke.PACKAGE_SHA='71d30935fe7a2e6ee5ca7d846cd4d1e4bf9bcebcd4a45c128e521c55a6e603e6'
    smoke.ELF_SHA='7107b16a32c76b4fb4bff959ea9bb57dd20b4285684752f00d533eb28fded332'
    smoke.PANEL_REVISION='attachments-connections'

if __name__=='__main__':
    try:configure();smoke.run()
    except smoke.Guard as error:raise SystemExit('PANEL_PROJECT_BLOCKED: '+str(error)) from None
    except KeyboardInterrupt:raise SystemExit('PANEL_PROJECT_BLOCKED: interrupted') from None
    except Exception:raise SystemExit('PANEL_PROJECT_BLOCKED: private details suppressed') from None
