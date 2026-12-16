import io,json,pathlib,sys,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).parent/'cloud'))
import provider_output_recovery as backend
from test_provider_output_recovery import Transport,stream,BODY,continued_text
import output_recovery_probe as subject
from native_output_probe import LARGE_MARKER,ROW_TEXT

def dataset():return json.dumps({'marker':LARGE_MARKER,'rows':[{'n':n,'text':ROW_TEXT} for n in range(1,subject.BOUNDED_ROWS+1)]})

def actual_stream(text,continued=True,usage=2048):
    cut=len(text)//2;first=text[:cut]
    replies=[stream(first,'length',usage=usage),stream(continued_text(first[-backend.ANCHOR_CHARS:],text[cut:]),usage=usage)] if continued else [stream(text,usage=usage)]
    response=backend.RecoveryResponse(Transport(replies),json.dumps(BODY).encode());raw=b''
    while True:
        block=response.read1()
        if not block:break
        raw+=block
    response.close();return raw

class RecoveryProbeTests(unittest.TestCase):
    def test_actual_backend_recovery_and_parser_verify_full_dataset_without_claiming_single_request_token_removal(self):
        result=subject.read_stream(io.BytesIO(actual_stream(dataset())),large=True)
        self.assertEqual(result['bounded_output_recovery'],'PASS')
        self.assertEqual(result['dataset_rows_requested'],300);self.assertEqual(result['stress400_retest'],'NOT TESTED')
        self.assertTrue(result['recovery_exercised']);self.assertEqual(result['output_recovery']['provider_calls'],2)
        self.assertEqual(result['per_request_token_limit_removed'],'NOT VERIFIED')
        self.assertEqual(result['reported_completion_tokens'],4096)
        self.assertFalse(result['token_count_estimated_from_bytes'])

    def test_full_large_response_without_actual_recovery_is_only_partial_recovery_proof(self):
        result=subject.read_stream(io.BytesIO(actual_stream(dataset(),False)),True)
        self.assertEqual(result['bounded_output_recovery'],'PARTIAL')
        self.assertFalse(result['recovery_exercised'])

    def test_missing_usage_never_becomes_a_token_removal_proof_or_a_byte_estimate(self):
        result=subject.read_stream(io.BytesIO(actual_stream(dataset(),usage=None)),True)
        self.assertEqual(result['bounded_output_recovery'],'PASS')
        self.assertIsNone(result['reported_completion_tokens'])
        self.assertEqual(result['per_request_token_limit_removed'],'NOT VERIFIED')

    def test_missing_policy_or_inconsistent_anchor_counts_cannot_pass(self):
        raw=actual_stream(dataset())
        without=b'\n'.join(line for line in raw.split(b'\n') if not line.startswith(subject.COMMENT))
        changed=raw.replace(b'"anchors_verified":1',b'"anchors_verified":0')
        for body in (without,changed):self.assertEqual(subject.read_stream(io.BytesIO(body),True)['bounded_output_recovery'],'FAIL')

    def test_complete_stream_with_wrong_dataset_is_not_accepted(self):
        result=subject.read_stream(io.BytesIO(actual_stream('{"marker":"wrong","rows":[]}')),True)
        self.assertEqual(result['bounded_output_recovery'],'FAIL')

    def test_small_marker_is_separate_and_requires_complete_policy(self):
        result=subject.read_stream(io.BytesIO(actual_stream(subject.SMALL_MARKER,False)))
        self.assertEqual(result['candidate_small_output'],'PASS')
        self.assertEqual(result['bounded_output_recovery'],'NOT TESTED')

    def test_policy_projection_never_reflects_unknown_strings_or_private_fields(self):
        result=subject.project_policy({'policy':'provider_default_continuation','headers':'PRIVATE_FIXTURE','error_code':'PRIVATE_FIXTURE','provider_calls':True})
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result));self.assertNotIn('provider_calls',result)

    def test_original_400_row_case_is_separately_validated_and_identified(self):
        with patch.object(subject,'BOUNDED_ROWS',400):
            result=subject.read_stream(io.BytesIO(actual_stream(dataset())),True)
        self.assertEqual(result['dataset_rows_requested'],400)
        self.assertEqual(result['bounded_output_recovery'],'PASS');self.assertEqual(result['stress400_retest'],'PASS')
        self.assertEqual(result['per_request_token_limit_removed'],'NOT VERIFIED')

    def test_selecting_400_never_accepts_the_previous_300_row_result(self):
        body=actual_stream(dataset())
        with patch.object(subject,'BOUNDED_ROWS',400):result=subject.read_stream(io.BytesIO(body),True)
        self.assertEqual(result['bounded_output_recovery'],'FAIL');self.assertEqual(result['stress400_retest'],'FAIL')

    def test_generated_history_window_evidence_is_required_and_cannot_exceed_bound(self):
        raw=actual_stream(dataset())
        for original,replacement in [(b'"generated_history_window_bytes":4096',b'"generated_history_window_bytes":8192'),(b'"original_messages_preserved":true',b'"original_messages_preserved":false')]:
            result=subject.read_stream(io.BytesIO(raw.replace(original,replacement)),True)
            self.assertEqual(result['bounded_output_recovery'],'FAIL')

if __name__=='__main__':unittest.main()


class ManagedFailureProjectionTests(unittest.TestCase):
    def test_failure_cause_and_timings_survive_without_private_values_or_done(self):
        raw=b': kanus-resource-window {"ready_at_unix":100,"deadline_unix":1300,"request_window_seconds":1200}\n\n'
        raw+=b'event: error\ndata: {"error":{"code":"managed_request_failed","reason":"request_deadline_elapsed","private":"PRIVATE_FIXTURE","resource_window":{"ready_at_unix":100,"deadline_unix":1300,"observed_at_unix":1301,"request_window_seconds":1200,"private":"PRIVATE_FIXTURE"}}}\n\n'
        result=subject.read_stream(io.BytesIO(raw),True)
        self.assertEqual(result['bounded_output_recovery'],'FAIL')
        self.assertEqual(result['managed_failure_reason'],'request_deadline_elapsed')
        self.assertEqual(result['resource_window']['request_window_seconds'],1200)
        self.assertFalse(result['done']);self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result))

    def test_unknown_reason_is_suppressed_not_guessed(self):
        raw=b'data: {"error":{"code":"managed_request_failed","reason":"PRIVATE_FIXTURE"}}\n\n'
        result=subject.read_stream(io.BytesIO(raw),True)
        self.assertIsNone(result['managed_failure_reason']);self.assertFalse(result['done'])

class LifecycleFailureProjectionTests(unittest.TestCase):
    def test_preparation_failure_is_preserved_without_private_lifecycle_fields(self):
        raw=b'data: {"error":{"code":"managed_request_failed","reason":"startup_deadline_elapsed","resource_window":{"created_unix":1000,"deadline_unix":2200},"lifecycle":{"phase":"failed","failure_stage":"preparing","boot_limit_seconds":600,"request_limit_seconds":1200,"heartbeat_lease_seconds":60,"preparing_at_unix":1000,"failed_at_unix":1600,"credential":"PRIVATE_FIXTURE"}}}\n\n'
        result=subject.read_stream(io.BytesIO(raw),True)
        self.assertEqual(result['managed_failure_reason'],'startup_deadline_elapsed')
        self.assertEqual(result['lifecycle']['boot_limit_seconds'],600)
        self.assertEqual(result['lifecycle']['failure_stage'],'preparing')
        self.assertEqual(result['bounded_output_recovery'],'FAIL');self.assertFalse(result['done'])
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result))

    def test_unknown_phase_and_failure_reason_are_not_reported_as_known(self):
        raw=b'data: {"error":{"code":"managed_request_failed","reason":"PRIVATE_FIXTURE","lifecycle":{"phase":"PRIVATE_FIXTURE","failure_stage":"PRIVATE_FIXTURE","boot_limit_seconds":-1}}}\n\n'
        result=subject.read_stream(io.BytesIO(raw),True)
        self.assertIsNone(result['managed_failure_reason']);self.assertEqual(result['lifecycle'],{})

class AdmissionFailureTests(unittest.TestCase):
    def test_known_admission_reason_is_preserved_without_fake_sse_or_private_message(self):
        import urllib.error
        body=io.BytesIO(b'{"error":"managed_request_not_admitted","reason":"provider_start_pending","message":"PRIVATE_FIXTURE"}')
        error=urllib.error.HTTPError('https://private.invalid',503,'private',{},body)
        result=subject.admission_failure(error,True)
        self.assertEqual(result['managed_failure_reason'],'provider_start_pending')
        self.assertEqual(result['bounded_output_recovery'],'FAIL');self.assertFalse(result['done'])
        self.assertEqual(result['model_http_status'],503);self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result))
