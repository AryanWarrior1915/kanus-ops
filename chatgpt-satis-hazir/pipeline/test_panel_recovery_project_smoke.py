import json,pathlib,tempfile,unittest
from unittest.mock import patch
import panel_recovery_project_smoke as subject

SOURCE='ea36e41bf7b7834b11d9963e37c0f968b48492221d5009c2660bb7d393ae82e8'
ORIGIN='https://kanus-go-'+SOURCE[:10]+'---us-commerce-iqhblf63dq-ez.a.run.app'

class PanelRecoveryRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=pathlib.Path(self.temp.name)
        (self.root/'config-vps-manifest.json').write_text(json.dumps({'cloud_source_sha256':SOURCE}))

    def test_wrong_origin_stops_before_any_panel_configuration_or_model_request(self):
        with patch.object(subject,'ROOT',self.root),patch.object(subject,'get',return_value=(200,{'X-KANUS-Managed-Origin':'https://old.invalid'},b'ok')),patch.object(subject.project,'configure') as configure,patch.object(subject.smoke,'run') as run:
            with self.assertRaisesRegex(subject.Guard,'before_panel_request'):subject.run()
            configure.assert_not_called();run.assert_not_called()

    def test_exact_origin_allows_current_linux_project_harness(self):
        with patch.object(subject,'ROOT',self.root),patch.object(subject,'get',return_value=(200,{'X-KANUS-Managed-Origin':ORIGIN},b'ok')),patch.object(subject.project,'MARKER'),patch.object(subject.project,'configure') as configure,patch.object(subject.smoke,'run') as run:
            subject.run();configure.assert_called_once();run.assert_called_once()

if __name__=='__main__':unittest.main()
