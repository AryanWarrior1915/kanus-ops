import dataclasses,json,unittest,urllib.error
from unittest.mock import patch
import lease_observation as subject
import test_controller_integration as fixture

class LeaseObservationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.ControllerIntegration();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def error_frame(self,body):
        rows=[json.loads(line[6:]) for line in body.splitlines() if line.startswith(b'data: ') and b'managed_request_failed' in line]
        self.assertEqual(len(rows),1);self.assertNotIn(b'[DONE]',body)
        return rows[0]['error']

    def test_original_startup_reason_survives_managed_worker_exception_mask(self):
        f=self.f
        f.policy=dataclasses.replace(f.policy,boot_seconds=3)
        f.controller.policies={'a100':f.policy}
        f.provider.model_ready=lambda p:False
        status,body=f.call();error=self.error_frame(body)
        self.assertEqual(status,'200 OK')
        self.assertEqual(error['reason'],'startup_deadline_elapsed')
        self.assertEqual(error['lifecycle']['failure_stage'],'preparing')
        self.assertEqual(error['lifecycle']['boot_limit_seconds'],3)
        self.assertNotIn('ready_observed_at_unix',error['lifecycle'])
        self.assertEqual(f.provider.starts,1);self.assertEqual(f.store.view('a100')['leases'],{})
        self.assertEqual(f.app.registry.entries,{})
        self.assertNotIsInstance(f.app.client.controller,subject.ObservedController)

    def test_http_503_is_not_guessed_to_be_capacity_and_never_leaks_provider_body(self):
        f=self.f
        def fail(p,operation):
            raise urllib.error.HTTPError('https://private.invalid',503,'PRIVATE_FIXTURE',{},None)
        f.provider.start=fail
        _,body=f.call();error=self.error_frame(body)
        self.assertEqual(error['reason'],'provider_http_503')
        self.assertNotIn(b'PRIVATE_FIXTURE',body);self.assertNotIn(b'private.invalid',body)
        self.assertNotIn(b'ZONE_RESOURCE_POOL',body)
        self.assertEqual(f.store.view('a100')['leases'],{})

    def test_success_delegates_one_acquire_and_never_changes_original_controller(self):
        f=self.f;original=f.app.client.controller
        with patch.object(f.controller,'acquire',wraps=f.controller.acquire) as acquire:
            status,body=f.call()
        self.assertEqual(status,'200 OK');self.assertIn(b'[DONE]',body)
        self.assertEqual(acquire.call_count,1);self.assertIs(f.app.client.controller,original)
        self.assertEqual(f.provider.starts,1);self.assertEqual(f.store.view('a100')['leases'],{})

    def test_observers_are_separate_and_unknown_exception_details_are_discarded(self):
        first=subject.ObservedController(self.f.controller);second=subject.ObservedController(self.f.controller)
        with patch.object(self.f.controller,'ensure_ready',side_effect=RuntimeError('PRIVATE_FIXTURE')):
            with self.assertRaises(RuntimeError):first.ensure_ready(self.f.policy,'public')
        self.assertEqual(first.lease_observation()['failure_code'],'preparation_failed')
        self.assertEqual(second.lease_observation(),{'phase':'created'})
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(first.lease_observation()))

if __name__=='__main__':unittest.main()
