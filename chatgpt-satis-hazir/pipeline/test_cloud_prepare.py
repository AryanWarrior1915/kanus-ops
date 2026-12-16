import contextlib, importlib.util, io, json, pathlib, sys, unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location(
    "cloud_prepare", ROOT / "cloud_prepare.py"
)
subject = importlib.util.module_from_spec(spec)
spec.loader.exec_module(subject)


class RuntimePreparationTests(unittest.TestCase):
    def test_recovery_candidate_requires_its_own_adapter_evidence(self):
        value={'protocol':'kanus-go-managed-v1','role':'commerce','source_sha256':'fixture','daily_runtime_enforced':False,'max_uptime':3600,'idle':600,'runtime_profile_verified':True,**{k:True for k in ['adapter_available','policy_matches','watchdog_fresh','quiescent','discard_opt_in','ready']}}
        self.assertFalse(subject.ready_gate(value,'commerce','fixture',False,True,output_recovery=True))
        value.update(output_recovery_enabled=True,output_recovery_adapter_verified=True)
        self.assertTrue(subject.ready_gate(value,'commerce','fixture',False,True,output_recovery=True))
        value['output_recovery_adapter_verified']=False
        self.assertFalse(subject.ready_gate(value,'commerce','fixture',False,True,output_recovery=True))

    def test_recovery_and_native_modes_are_rejected_before_any_cloud_command(self):
        with patch.object(subject,'cloud_json') as cloud:
            with self.assertRaisesRegex(subject.Blocked,'mutually_exclusive'):subject.main(native_output_context=True,output_recovery=True)
            cloud.assert_not_called()

    def test_native_preparation_waits_only_for_natural_shutdown_without_mutation(self):
        base={'name':subject.INSTANCE,'id':'6979174631840438511','zone':'/zones/'+subject.ZONE}
        with patch.object(subject,'cloud_json',side_effect=[dict(base,status='RUNNING'),dict(base,status='STOPPING'),dict(base,status='TERMINATED')]) as read,patch.object(subject.time,'sleep') as sleep,contextlib.redirect_stdout(io.StringIO()):
            result=subject.wait_native_worker_stopped()
        self.assertEqual(result['status'],'TERMINATED')
        self.assertEqual(sleep.call_count,2)
        self.assertTrue(all(c.args[0][:3]==['compute','instances','describe'] for c in read.call_args_list))

    def test_native_wait_timeout_does_not_stop_or_reset_anything(self):
        vm={'name':subject.INSTANCE,'id':'6979174631840438511','zone':'/zones/'+subject.ZONE,'status':'RUNNING'}
        with patch.object(subject,'cloud_json',return_value=vm) as read,patch.object(subject.time,'monotonic',side_effect=[0,0,721]),patch.object(subject.time,'sleep'),contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(subject.Blocked,'worker_still_active_no_vm_action_sent'):subject.wait_native_worker_stopped()
        self.assertTrue(all(c.args[0][:3]==['compute','instances','describe'] for c in read.call_args_list))

    def test_native_candidate_requires_verified_adapter_not_only_runtime_readiness(self):
        value={'protocol':'kanus-go-managed-v1','role':'commerce','source_sha256':'fixture','daily_runtime_enforced':False,'max_uptime':3600,'idle':600,'runtime_profile_verified':True,**{k:True for k in ['adapter_available','policy_matches','watchdog_fresh','quiescent','discard_opt_in','ready']}}
        self.assertFalse(subject.ready_gate(value,'commerce','fixture',False,True,True))
        value.update(native_output_policy_enabled=True,native_adapter_verified=True)
        self.assertTrue(subject.ready_gate(value,'commerce','fixture',False,True,True))
    def test_verified_daily_source_can_prepare_sixty_minute_profile(self):
        source=(ROOT/'cloud/reference/inference_lifecycle.py').read_text()
        revised=subject.prepare_controller_source(source,True,True)
        self.assertIn('KANUS_RUNTIME_PROFILE_FOR',revised)
        previous=subject.patch_source(source)
        self.assertEqual(subject.prepare_controller_source(previous,True,True),revised)
        self.assertEqual(subject.prepare_controller_source(revised,True,True),revised)

    def test_unknown_modified_sixty_minute_source_is_not_normalized(self):
        source=(ROOT/'cloud/reference/inference_lifecycle.py').read_text()
        revised=subject.prepare_controller_source(source,True,True)
        with self.assertRaises(subject.Blocked):
            subject.prepare_controller_source(revised+'\nunknown_overlay=True\n',True,True)

    def test_sixty_minute_candidate_requires_matching_runtime_evidence(self):
        value={'protocol':'kanus-go-managed-v1','role':'watchdog','source_sha256':'fixture','daily_runtime_enforced':False,**{k:True for k in ['adapter_available','policy_matches','watchdog_fresh','quiescent','discard_opt_in','ready']}}
        self.assertFalse(subject.ready_gate(value,'watchdog','fixture',False,True))
        value.update(max_uptime=3600,idle=600,runtime_profile_verified=True)
        self.assertTrue(subject.ready_gate(value,'watchdog','fixture',False,True))
        value['max_uptime']=1800
        self.assertFalse(subject.ready_gate(value,'watchdog','fixture',False,True))

class PreparationTests(unittest.TestCase):
    def test_vm_identity_and_stopped_state_gate(self):
        vm = {
            "name": subject.INSTANCE,
            "zone": "projects/p/zones/" + subject.ZONE,
            "id": "6979174631840438511",
            "status": "TERMINATED",
        }
        self.assertEqual(subject.safe_vm(vm)["status"], "TERMINATED")
        for field, value in [("name", "other"), ("id", ""), ("status", "RUNNING")]:
            changed = dict(vm)
            changed[field] = value
            with self.assertRaises(subject.Blocked):
                subject.safe_vm(changed)

    def test_traffic_cannot_be_reassigned_if_existing_rollout_is_ambiguous(self):
        self.assertEqual(
            subject.active_revision(
                {"status": {"traffic": [{"percent": 100, "revisionName": "old"}]}}
            ),
            "old",
        )
        with self.assertRaises(subject.Blocked):
            subject.active_revision(
                {
                    "status": {
                        "traffic": [
                            {"percent": 50, "revisionName": "a"},
                            {"percent": 50, "revisionName": "b"},
                        ]
                    }
                }
            )

    def test_only_pinned_existing_google_registry_images_are_accepted(self):
        image = "europe-west4-docker.pkg.dev/project/repo/image@sha256:" + "a" * 64
        self.assertEqual(
            subject.pinned_image({"status": {"imageDigest": image}}), image
        )
        for bad in [
            "gcr.io/project/image:latest",
            "evil.example/image@sha256:" + "a" * 64,
        ]:
            with self.assertRaises(subject.Blocked):
                subject.pinned_image({"status": {"imageDigest": bad}})

    def test_scheduler_must_target_the_existing_watchdog_without_changes(self):
        job = {
            "state": "ENABLED",
            "schedule": "* * * * *",
            "httpTarget": {
                "httpMethod": "POST",
                "uri": "https://watchdog.run.app/internal/reconcile",
                "oidcToken": {"serviceAccountEmail": "PUBLIC_FIXTURE_ACCOUNT"},
            },
        }
        self.assertTrue(subject.valid_scheduler(job, "https://watchdog.run.app"))
        job["state"] = "PAUSED"
        self.assertFalse(subject.valid_scheduler(job, "https://watchdog.run.app"))

    def test_candidate_ready_requires_every_runtime_gate(self):
        value = {
            "protocol": "kanus-go-managed-v1",
            "role": "watchdog",
            "source_sha256": "fixture",
            "adapter_available": True,
            "policy_matches": True,
            "watchdog_fresh": True,
            "quiescent": True,
            "discard_opt_in": True,
            "ready": True,
        }
        self.assertTrue(subject.ready_gate(value, "watchdog", "fixture"))
        for key in [
            "adapter_available",
            "policy_matches",
            "watchdog_fresh",
            "quiescent",
            "discard_opt_in",
            "ready",
        ]:
            changed = dict(value)
            changed[key] = False
            self.assertFalse(subject.ready_gate(changed, "watchdog", "fixture"))
        self.assertFalse(
            subject.ready_gate(
                value, "watchdog", "fixture", daily_runtime_enforced=False
            )
        )
        value["daily_runtime_enforced"] = False
        self.assertTrue(
            subject.ready_gate(
                value, "watchdog", "fixture", daily_runtime_enforced=False
            )
        )
        self.assertFalse(subject.ready_gate(value, "watchdog", "fixture"))

    def test_diagnostic_mode_cannot_change_runtime_policy(self):
        with self.assertRaisesRegex(subject.Blocked, "cannot_be_diagnostic"):
            subject.main(diagnostics_only=True, disable_daily_runtime=True)

    def test_controller_is_prepared_for_copy_without_changing_base_runtime_user(self):
        source = (ROOT / "cloud/reference/inference_lifecycle.py").read_text()
        self.assertEqual(subject.prepare_controller_source(source, False), source)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            changed = subject.prepare_controller_source(source, True)
        self.assertIn("KANUS_DAILY_RUNTIME_DISABLED_FOR", changed)
        self.assertIn('"runtime_user_changed": false', output.getvalue())
        dockerfile = (ROOT / "cloud/Dockerfile").read_text()
        self.assertNotIn("\nUSER ", dockerfile)
        self.assertNotIn("\nRUN ", dockerfile)
        self.assertIn("COPY inference_lifecycle.py /app/", dockerfile)

    def test_inline_sensitive_code_or_unknown_controller_cannot_be_copied_or_patched(
        self,
    ):
        for source, change in [
            ('password="invalid-fixture-not-a-secret"', False),
            ("class Unknown: pass", True),
        ]:
            with self.assertRaises(subject.Blocked):
                subject.prepare_controller_source(source, change)

    def test_verified_overlay_can_be_reused_but_unknown_gunicorn_config_cannot(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            directory = pathlib.Path(folder)
            loader = directory / "gunicorn.conf.py"
            target = directory / "kanus_go_target.json"
            metadata = dict(
                project=subject.PROJECT,
                zone=subject.ZONE,
                instance=subject.INSTANCE,
                instance_id="6979174631840438511",
                model=subject.MODEL,
                role="watchdog",
                source_sha256="8007d7e86455162e76990e13f006cd004c7558b4ae136396dd19e0e9c0786753",
            )
            target.write_text(json.dumps(metadata))

            def run():
                with patch.object(
                    pathlib,
                    "Path",
                    side_effect=lambda value: (
                        loader if value == "/app/gunicorn.conf.py" else target
                    ),
                ), contextlib.redirect_stdout(io.StringIO()) as output:
                    exec(subject.known_base_probe("watchdog"), {})
                return output.getvalue().strip()

            self.assertEqual(run(), "ABSENT")
            loader.write_bytes((ROOT / "cloud/gunicorn.conf.py").read_bytes())
            self.assertEqual(run(), "VERIFIED_KANUS_BASE")
            target.write_text(json.dumps(dict(metadata,source_sha256=subject.CURRENT_RUNTIME_SOURCE)))
            self.assertEqual(run(), "VERIFIED_KANUS_BASE")
            target.write_text(json.dumps(dict(metadata,source_sha256='unknown')))
            self.assertEqual(run(), "PRESENT")
            target.write_text(json.dumps(dict(metadata, role="commerce")))
            self.assertEqual(run(), "PRESENT")
            target.write_text(json.dumps(metadata))
            loader.write_text("unknown loader")
            self.assertEqual(run(), "PRESENT")

    def test_public_ingress_is_checked_not_granted(self):
        self.assertFalse(subject.public_invoker({"bindings": []}))
        self.assertTrue(
            subject.public_invoker(
                {"bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]}
            )
        )

    def test_commerce_health_probe_path_must_survive_isolated_tag_routing(self):
        for path in ("/health", "/healthz", "/ready", "/readyz"):
            self.assertTrue(
                subject.valid_commerce_probes(
                    {"startupProbe": {"httpGet": {"path": path}}}
                )
            )
        self.assertFalse(
            subject.valid_commerce_probes(
                {"startupProbe": {"httpGet": {"path": "/license/mint"}}}
            )
        )
        self.assertTrue(
            subject.valid_commerce_probes(
                {"startupProbe": {"tcpSocket": {"port": 8080}}}
            )
        )

    def test_cli_errors_do_not_expose_raw_provider_details(self):
        result = type(
            "Result",
            (),
            {
                "returncode": 1,
                "stderr": "PERMISSION_DENIED PRIVATE_FIXTURE_DETAILS",
                "stdout": "",
            },
        )()
        with patch.object(subject.subprocess, "run", return_value=result):
            with self.assertRaises(subject.Blocked) as caught:
                subject.execute(["gcloud", "fixture"])
        self.assertEqual(str(caught.exception), "gcloud:PERMISSION_DENIED")

    def test_docker_errors_report_stage_and_allowlisted_reason_without_private_details(
        self,
    ):
        for detail, expected in [
            ("unauthorized: PRIVATE_FIXTURE_DETAILS", "REGISTRY_UNAUTHORIZED"),
            (
                "error getting credentials: PRIVATE_FIXTURE_DETAILS",
                "CREDENTIAL_HELPER_FAILED",
            ),
            (
                "Cannot connect to the Docker daemon: PRIVATE_FIXTURE_DETAILS",
                "DAEMON_UNAVAILABLE",
            ),
            ("unrecognized PRIVATE_FIXTURE_DETAILS", "COMMAND_FAILED"),
            (
                "failed request PRIVATE_FIXTURE_DETAILS: connect: connection refused",
                "NETWORK_CONNECTION_REFUSED",
            ),
        ]:
            result = type(
                "Result", (), {"returncode": 1, "stderr": detail, "stdout": ""}
            )()
            with patch.object(
                subject.subprocess, "run", return_value=result
            ), contextlib.redirect_stdout(io.StringIO()) as output:
                with self.assertRaises(subject.Blocked) as caught:
                    subject.execute(["docker", "pull", "PUBLIC_FIXTURE_IMAGE"])
                self.assertEqual(str(caught.exception), "docker:pull:" + expected)
                self.assertNotIn("PRIVATE_FIXTURE_DETAILS", output.getvalue())

    def test_push_failure_from_stdout_reports_only_safe_diagnostics(self):
        result = type(
            "Result",
            (),
            {
                "returncode": 1,
                "stdout": "unexpected HTTP status: 503 PRIVATE_FIXTURE_DETAILS",
                "stderr": "",
            },
        )()
        with patch.object(
            subject.subprocess, "run", return_value=result
        ), contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(
                subject.Blocked, "docker:push:REGISTRY_TRANSIENT"
            ):
                subject.execute(["docker", "push", "PUBLIC_FIXTURE_IMAGE"])
            self.assertNotIn("PRIVATE_FIXTURE_DETAILS", output.getvalue())
            self.assertIn('"http_status_codes": ["503"]', output.getvalue())

    def test_only_explicit_transient_push_failures_are_retried_with_a_fixed_limit(self):
        with patch.object(
            subject,
            "execute",
            side_effect=[
                subject.Blocked("docker:push:REGISTRY_TRANSIENT"),
                "fixture-success",
            ],
        ) as execute, patch.object(
            subject.time, "sleep"
        ) as sleep, contextlib.redirect_stdout(
            io.StringIO()
        ):
            self.assertEqual(
                subject.push_image("PUBLIC_FIXTURE_IMAGE", {}), "fixture-success"
            )
            self.assertEqual(execute.call_count, 2)
            sleep.assert_called_once_with(5)
        for reason, count in [
            ("REGISTRY_UNAUTHORIZED", 1),
            ("COMMAND_FAILED", 1),
            ("REGISTRY_TRANSIENT", 3),
        ]:
            with patch.object(
                subject, "execute", side_effect=subject.Blocked("docker:push:" + reason)
            ) as execute, patch.object(
                subject.time, "sleep"
            ), contextlib.redirect_stdout(
                io.StringIO()
            ):
                with self.assertRaises(subject.Blocked):
                    subject.push_image("PUBLIC_FIXTURE_IMAGE", {})
                self.assertEqual(execute.call_count, count)

    def test_connection_refusal_relays_same_image_and_environment_without_new_identity(
        self,
    ):
        environment = {"DOCKER_CONFIG": "PUBLIC_FIXTURE_HELPER_REFERENCE"}
        with patch.object(
            subject,
            "execute",
            side_effect=subject.Blocked("docker:push:NETWORK_CONNECTION_REFUSED"),
        ) as execute, patch.object(
            subject.registry_publish, "publish"
        ) as relay, contextlib.redirect_stdout(
            io.StringIO()
        ):
            subject.push_image("PUBLIC_FIXTURE_IMAGE", environment)
            execute.assert_called_once()
            relay.assert_called_once_with("PUBLIC_FIXTURE_IMAGE", environment, execute)

    def test_failed_watchdog_gate_blocks_before_any_build_or_deployment(self):
        vm = {
            "name": subject.INSTANCE,
            "zone": "projects/p/zones/" + subject.ZONE,
            "id": "6979174631840438511",
            "status": "TERMINATED",
        }
        description = {
            "status": {
                "traffic": [{"percent": 100, "revisionName": "old"}],
                "url": "https://watchdog.run.app",
            },
            "spec": {"template": {"spec": {"containers": [{}]}}},
        }

        def metadata(args, timeout=60):
            return vm if args[:2] == ["compute", "instances"] else {"state": "PAUSED"}

        with patch.object(
            subject.shutil, "which", return_value="fixture-tool"
        ), patch.object(
            subject, "verify_bundle", return_value="fixture-source"
        ), patch.object(
            subject, "service", return_value=description
        ), patch.object(
            subject, "cloud_json", side_effect=metadata
        ), patch.object(
            subject, "execute"
        ) as mutation:
            with self.assertRaisesRegex(subject.Blocked, "scheduler_not_verified"):
                subject.main()
            mutation.assert_not_called()

    def test_verified_watchdog_is_reused_without_deployment_or_traffic_mutation(self):
        previous = "ad303bfe0540e1266074f0656fa99200b9f22fa6e9afcee4f47027a63a06ebeb"
        self.assert_watchdog_reused(previous)

    def test_diagnostic_candidate_reuses_verified_live_watchdog_and_leaves_vps_unchanged(
        self,
    ):
        self.assert_watchdog_reused(
            "8007d7e86455162e76990e13f006cd004c7558b4ae136396dd19e0e9c0786753",
            diagnostics_only=True,
        )

    def test_diagnostic_mode_cannot_prepare_or_promote_an_unverified_watchdog(self):
        self.assert_watchdog_reused(
            "unknown-source", diagnostics_only=True, must_block=True
        )

    def test_current_sixty_minute_watchdog_is_reused_without_traffic_mutation(self):
        self.assert_watchdog_reused(subject.CURRENT_RUNTIME_SOURCE,runtime_profile=True)

    def test_native_output_candidate_still_reuses_verified_current_watchdog(self):
        self.assert_watchdog_reused(subject.CURRENT_RUNTIME_SOURCE,runtime_profile=True,native_output_context=True)

    def assert_watchdog_reused(
        self, previous, diagnostics_only=False, must_block=False, runtime_profile=False, native_output_context=False
    ):
        vm = {
            "name": subject.INSTANCE,
            "zone": "/zones/" + subject.ZONE,
            "id": "6979174631840438511",
            "status": "TERMINATED",
        }

        def description(name):
            return {
                "status": {
                    "traffic": [{"percent": 100, "revisionName": name + "-old"}],
                    "url": "https://watchdog.run.app",
                },
                "spec": {"template": {"spec": {"containers": [{}]}}},
            }

        readiness = {
            "protocol": "kanus-go-managed-v1",
            "role": "watchdog",
            "source_sha256": previous,
            **{
                key: True
                for key in [
                    "ready",
                    "adapter_available",
                    "policy_matches",
                    "watchdog_fresh",
                    "quiescent",
                    "discard_opt_in",
                ]
            },
        }
        if runtime_profile:
            readiness.update(daily_runtime_enforced=False,max_uptime=3600,idle=600,runtime_profile_verified=True)

        def metadata(args, timeout=60):
            if args[:2] == ["compute", "instances"]:
                return vm
            if args[:2] == ["scheduler", "jobs"]:
                return {
                    "state": "ENABLED",
                    "schedule": "* * * * *",
                    "httpTarget": {
                        "httpMethod": "POST",
                        "uri": "https://watchdog.run.app/internal/reconcile",
                        "oidcToken": {"serviceAccountEmail": "PUBLIC_FIXTURE_ACCOUNT"},
                    },
                }
            if args[:3] == ["run", "services", "get-iam-policy"]:
                return {
                    "bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]
                }
            if args[:2] == ["logging", "read"]:
                self.assertIn('revision_name="us-watchdog-old"', args[2])
                return [{"httpRequest": {"status": 200}}]
            return {
                "status": {"imageDigest": "gcr.io/fixture/image@sha256:" + "a" * 64}
            }

        @contextlib.contextmanager
        def proxy(*args):
            yield "http://127.0.0.1:1"

        with patch.object(subject.shutil, "which", return_value="tool"), patch.object(
            subject, "verify_bundle", return_value="fixed-source"
        ), patch.object(subject, "service", side_effect=description), patch.object(
            subject, "cloud_json", side_effect=metadata
        ), patch.object(
            subject, "service_proxy", side_effect=proxy
        ), patch.object(
            subject, "get_ready", return_value=readiness
        ), patch.object(
            subject, "gcloud"
        ) as mutate, patch.object(
            subject, "execute", return_value="fixture-version"
        ) as local, patch.object(
            subject,
            "deploy_candidate",
            return_value={
                "url": "https://fixture.run.app",
                "revisionName": "commerce-fixed",
            },
        ) as deploy, contextlib.redirect_stdout(
            io.StringIO()
        ) as output:
            if must_block:
                with self.assertRaisesRegex(
                    subject.Blocked, "diagnostic_requires_existing_verified_watchdog"
                ):
                    subject.main(diagnostics_only=diagnostics_only)
                deploy.assert_not_called()
                mutate.assert_not_called()
                return
            subject.main(diagnostics_only=diagnostics_only,runtime_profile=runtime_profile,native_output_context=native_output_context)
            mutate.assert_not_called()
            local.assert_called_once_with(
                ["docker", "info", "--format={{.ServerVersion}}"], timeout=20
            )
            self.assertEqual(deploy.call_count, 1)
            self.assertEqual(
                deploy.call_args.args[:3], ("us-commerce", "commerce", "fixed-source")
            )
            self.assertEqual(
                deploy.call_args.kwargs,
                {"diagnostics_only": True} if diagnostics_only else {"disable_daily_runtime":True,"runtime_profile":True,**({'native_output_context':True} if native_output_context else {})} if runtime_profile else {},
            )
            if diagnostics_only:
                self.assertIn(
                    '"cloud_stage": "DIAGNOSTIC_CANDIDATE_READY"', output.getvalue()
                )
                self.assertIn('"production_vps_unchanged": true', output.getvalue())
                self.assertNotIn("READY_FOR_VPS_CONNECTION", output.getvalue())
            self.assertIn(
                '"watchdog_source_sha256": "' + previous + '"', output.getvalue()
            )

    def test_commerce_push_failure_never_promotes_the_prepared_watchdog(self):
        vm = {
            "name": subject.INSTANCE,
            "zone": "/zones/" + subject.ZONE,
            "id": "6979174631840438511",
            "status": "TERMINATED",
        }
        description = {
            "status": {
                "traffic": [{"percent": 100, "revisionName": "old"}],
                "url": "https://watchdog.run.app",
            },
            "spec": {"template": {"spec": {"containers": [{}]}}},
        }

        def metadata(args, timeout=60):
            if args[:2] == ["compute", "instances"]:
                return vm
            if args[:2] == ["scheduler", "jobs"]:
                return {
                    "state": "ENABLED",
                    "schedule": "* * * * *",
                    "httpTarget": {
                        "httpMethod": "POST",
                        "uri": "https://watchdog.run.app/internal/reconcile",
                        "oidcToken": {"serviceAccountEmail": "PUBLIC_FIXTURE_ACCOUNT"},
                    },
                }
            if args[:3] == ["run", "services", "get-iam-policy"]:
                return {
                    "bindings": [{"role": "roles/run.invoker", "members": ["allUsers"]}]
                }
            return {
                "status": {"imageDigest": "gcr.io/fixture/image@sha256:" + "a" * 64}
            }

        @contextlib.contextmanager
        def proxy(*args):
            yield "http://127.0.0.1:1"

        def deploy(name, *args):
            if name == "us-commerce":
                raise subject.Blocked("docker:push:REGISTRY_UNAUTHORIZED")
            return {"revisionName": "watchdog-candidate", "tag": "fixture"}

        with patch.object(subject.shutil, "which", return_value="tool"), patch.object(
            subject, "verify_bundle", return_value="source"
        ), patch.object(subject, "service", return_value=description), patch.object(
            subject, "cloud_json", side_effect=metadata
        ), patch.object(
            subject, "service_proxy", side_effect=proxy
        ), patch.object(
            subject, "get_ready", return_value={}
        ), patch.object(
            subject, "execute", return_value="fixture"
        ), patch.object(
            subject, "deploy_candidate", side_effect=deploy
        ) as candidate, patch.object(
            subject, "gcloud"
        ) as mutation, contextlib.redirect_stdout(
            io.StringIO()
        ):
            with self.assertRaisesRegex(
                subject.Blocked, "docker:push:REGISTRY_UNAUTHORIZED"
            ):
                subject.main()
            self.assertEqual(candidate.call_count, 2)
            mutation.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class LongRequestWindowTests(unittest.TestCase):
    def test_pinned_profile_and_outer_timeout_are_aligned(self):
        source=(subject.ROOT/'cloud/reference/inference_lifecycle.py').read_text()
        with contextlib.redirect_stdout(io.StringIO()):
            revised=subject.prepare_controller_source(source,True,True,True)
        self.assertIn('KANUS_REQUEST_WINDOW_SECONDS = 1200',revised)
        self.assertEqual(subject.commerce_timeout(True),1800)
        self.assertEqual(subject.commerce_timeout(False),1200)
        for disable,runtime in ((False,False),(True,False),(False,True)):
            with self.assertRaises(subject.Blocked):subject.prepare_controller_source(source,disable,runtime,True)

    def test_claimed_long_window_without_runtime_proof_cannot_pass_readiness(self):
        value={'protocol':'kanus-go-managed-v1','role':'commerce','source_sha256':'fixture','daily_runtime_enforced':False,'max_uptime':3600,'idle':600,'runtime_profile_verified':True,'output_recovery_enabled':True,'output_recovery_adapter_verified':True,**{k:True for k in ['adapter_available','policy_matches','watchdog_fresh','quiescent','discard_opt_in','ready']}}
        self.assertFalse(subject.ready_gate(value,'commerce','fixture',False,True,output_recovery=True,request_window=True))
        value.update(request_window_seconds=1200,request_window_verified=True)
        self.assertTrue(subject.ready_gate(value,'commerce','fixture',False,True,output_recovery=True,request_window=True))
        value['request_window_seconds']=600
        self.assertFalse(subject.ready_gate(value,'commerce','fixture',False,True,output_recovery=True,request_window=True))


class DailyStartsPreparationTests(unittest.TestCase):
    def test_unknown_or_enabled_start_policy_cannot_be_reused(self):
        v={'protocol':'kanus-go-managed-v1','role':'watchdog','source_sha256':'fixture','daily_runtime_enforced':False,'max_uptime':3600,'idle':600,'runtime_profile_verified':True,**{k:True for k in ['adapter_available','policy_matches','watchdog_fresh','quiescent','discard_opt_in','ready']}}
        self.assertFalse(subject.ready_gate(v,'watchdog','fixture',False,True,disable_daily_starts=True))
        v['daily_starts_enforced']=True
        self.assertFalse(subject.ready_gate(v,'watchdog','fixture',False,True,disable_daily_starts=True))
        v['daily_starts_enforced']=False
        self.assertTrue(subject.ready_gate(v,'watchdog','fixture',False,True,disable_daily_starts=True))
        self.assertFalse(subject.ready_gate(v,'watchdog','fixture',False,True))

    def test_both_controller_roles_patch_and_known_long_window_is_normalized(self):
        source=(ROOT/'cloud/reference/inference_lifecycle.py').read_text()
        with contextlib.redirect_stdout(io.StringIO()):
            commerce=subject.prepare_controller_source(source,True,True,True,True)
            watchdog=subject.prepare_controller_source(source,True,True,False,True)
            previous=subject.prepare_controller_source(source,True,True,True)
            rebuilt=subject.prepare_controller_source(previous,True,True,True,True)
        self.assertEqual(commerce,rebuilt)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(subject.prepare_controller_source(commerce,True,True,True,True),commerce)
            self.assertEqual(subject.prepare_controller_source(watchdog,True,True,False,True),watchdog)
        self.assertIn('KANUS_DAILY_STARTS_DISABLED_FOR',commerce)
        self.assertIn('KANUS_DAILY_STARTS_DISABLED_FOR',watchdog)
        self.assertIn('KANUS_REQUEST_WINDOW_SECONDS = 1200',commerce)
        self.assertNotIn('KANUS_REQUEST_WINDOW_SECONDS',watchdog)
        with self.assertRaises(subject.Blocked):subject.prepare_controller_source(source,False,False,False,True)


class ProviderGuardPreparationTests(unittest.TestCase):
    def test_guard_candidate_requires_verified_provider_adapter_not_only_ready(self):
        v={'protocol':'kanus-go-managed-v1','role':'commerce','source_sha256':'fixture','daily_runtime_enforced':False,'daily_starts_enforced':False,'max_uptime':3600,'idle':600,'runtime_profile_verified':True,**{k:True for k in ['adapter_available','policy_matches','watchdog_fresh','quiescent','discard_opt_in','ready']}}
        self.assertFalse(subject.ready_gate(v,'commerce','fixture',False,True,disable_daily_starts=True,provider_start_guard=True))
        v['provider_start_guard_verified']=True
        self.assertTrue(subject.ready_gate(v,'commerce','fixture',False,True,disable_daily_starts=True,provider_start_guard=True))
    def test_known_disabled_start_watchdog_is_recognized_and_not_required_to_have_commerce_guard(self):
        v={'protocol':'kanus-go-managed-v1','role':'watchdog','source_sha256':subject.CURRENT_NO_STARTS_SOURCE,'daily_runtime_enforced':False,'daily_starts_enforced':False,'max_uptime':3600,'idle':600,'runtime_profile_verified':True,**{k:True for k in ['adapter_available','policy_matches','watchdog_fresh','quiescent','discard_opt_in','ready']}}
        self.assertEqual(subject.CURRENT_NO_STARTS_SOURCE,'7997257bb4961b6f8a4a9fbdafbca1a9e607896fdb07d2b4efd00396273338cf')
        self.assertTrue(subject.ready_gate(v,'watchdog',subject.CURRENT_NO_STARTS_SOURCE,False,True,disable_daily_starts=True))
