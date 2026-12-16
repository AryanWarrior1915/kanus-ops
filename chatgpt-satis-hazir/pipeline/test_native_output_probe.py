import io,json,unittest
import native_output_probe as subject

def response(large=False,finish='stop',done=True,usage=12000,policy=True,provider_error=False):
    text=json.dumps({'marker':subject.LARGE_MARKER,'rows':[{'n':n,'text':subject.ROW_TEXT} for n in range(1,subject.ROWS+1)]}) if large else subject.SMALL_MARKER
    parts=[]
    if policy:
        parts.append(subject.COMMENT+json.dumps({'policy':'native_context','provider_profile':'llama-context-compatible','context_tokens':32768,'input_tokens':100,'requested_output_tokens':32668,'secret':'PRIVATE_FIXTURE'}).encode()+b'\n\n')
    frame={'choices':[{'index':0,'delta':{'content':text},'finish_reason':finish}]}
    if provider_error:frame['error']={'message':'PRIVATE_FIXTURE'}
    parts.append(('data: '+json.dumps(frame)+'\n\n').encode())
    if usage is not None:parts.append(('data: '+json.dumps({'choices':[],'usage':{'completion_tokens':usage}})+'\n\n').encode())
    if done:parts.append(b'data: [DONE]\n\n')
    return io.BytesIO(b''.join(parts))

class NativeOutputProbeTests(unittest.TestCase):
    def test_native_preflight_requires_actual_policy_and_complete_stream(self):
        result=subject.read_stream(response())
        self.assertEqual(result['native_preflight'],'PASS')
        self.assertEqual(result['large_output_acceptance'],'NOT TESTED')
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result))

    def test_large_pass_requires_reported_tokens_beyond_8192_and_full_structure(self):
        result=subject.read_stream(response(large=True),True)
        self.assertEqual(result['large_output_acceptance'],'PASS')
        self.assertEqual(result['reported_completion_tokens'],12000)
        self.assertFalse(result['token_count_estimated_from_bytes'])

    def test_missing_counter_is_partial_and_never_estimated_from_content_bytes(self):
        result=subject.read_stream(response(large=True,usage=None),True)
        self.assertEqual(result['large_output_acceptance'],'PARTIAL')
        self.assertIsNone(result['reported_completion_tokens'])

    def test_small_counter_length_missing_done_error_or_missing_policy_cannot_pass(self):
        for stream in [response(large=True,usage=2048),response(large=True,usage=8192),response(large=True,finish='length'),response(large=True,done=False),response(large=True,provider_error=True),response(large=True,policy=False)]:
            result=subject.read_stream(stream,True)
            self.assertEqual(result['large_output_acceptance'],'FAIL')

    def test_inconsistent_native_geometry_is_not_a_verified_policy(self):
        self.assertFalse(subject.native_geometry({'policy':'native_context','provider_profile':'llama-context-compatible','context_tokens':8192,'input_tokens':100,'requested_output_tokens':8192}))

    def test_missing_or_duplicate_dataset_rows_cannot_be_accepted(self):
        value={'marker':subject.LARGE_MARKER,'rows':[{'n':1,'text':subject.ROW_TEXT} for _ in range(subject.ROWS)]}
        self.assertFalse(subject.validate_rows(json.dumps(value)))

    def test_policy_projection_never_reflects_unknown_or_private_strings(self):
        result=subject.policy_projection({'policy':'native_context','error_code':'PRIVATE_FIXTURE','provider_profile':'PRIVATE_FIXTURE','headers':'PRIVATE_FIXTURE','context_tokens':True})
        self.assertNotIn('PRIVATE_FIXTURE',json.dumps(result))
        self.assertNotIn('context_tokens',result)

if __name__=='__main__':unittest.main()
