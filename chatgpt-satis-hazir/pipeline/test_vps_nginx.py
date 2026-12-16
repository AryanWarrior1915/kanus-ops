import pathlib
import tempfile
import unittest
from unittest.mock import patch
import vps_nginx as subject


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        (self.root / "snippets").mkdir()

    def write(self, path, body):
        (self.root / path).write_text(body)

    def routes(self, port=8790):
        return "\n".join(
            "location = "
            + p
            + " { proxy_pass http://127.0.0.1:"
            + str(port)
            + "; proxy_set_header Authorization $http_authorization; }"
            for p in [
                "/healthz",
                "/v1/credits/status",
                "/v1/models",
                "/v1/chat/completions",
            ]
        )

    def main(self, api, other=""):
        self.write(
            "nginx.conf",
            "events {} http { server { server_name api.kanus.org; "
            + api
            + " } "
            + other
            + " }",
        )

    def test_direct_routes_change_only_target_server(self):
        other = "server { server_name api-test.kanus.org; " + self.routes() + " }"
        self.main(self.routes(), other)
        before = (self.root / "nginx.conf").read_bytes()
        plan = subject.plan_routes(self.root)
        old, new = plan[self.root / "nginx.conf"]
        self.assertEqual(old, before)
        self.assertEqual(new.count(b":8791"), 4)
        self.assertIn(other.encode(), new)
        self.assertEqual((self.root / "nginx.conf").read_bytes(), before)

    def test_policy_upgrade_routes_only_the_existing_pipeline_and_keeps_other_site(
        self,
    ):
        other = "server { server_name api-test.kanus.org; " + self.routes(8791) + " }"
        self.main(self.routes(8791), other)
        before = (self.root / "nginx.conf").read_bytes()
        old, new = subject.plan_routes(self.root, 8791, 8792)[self.root / "nginx.conf"]
        self.assertEqual(old, before)
        self.assertEqual(new.count(b":8792"), 4)
        self.assertIn(other.encode(), new)
        self.assertEqual((self.root / "nginx.conf").read_bytes(), before)
        with self.assertRaisesRegex(subject.Guard, "unsupported_loopback"):
            subject.plan_routes(self.root, 8791, 8788)

    def test_dedicated_snippet_supported_without_other_edits(self):
        self.write("snippets/production.conf", self.routes())
        self.main("include snippets/production.conf;")
        plan = subject.plan_routes(self.root)
        self.assertEqual(list(plan), [self.root / "snippets/production.conf"])
        self.assertEqual(
            plan[self.root / "snippets/production.conf"][1].count(b":8791"), 4
        )

    def test_runtime_output_upgrade_accepts_8792_to_8793_without_touching_test_site(self):
        other="server { server_name api-test.kanus.org; "+self.routes(8788)+" }"
        self.main(self.routes(8792),other)
        before=(self.root/'nginx.conf').read_bytes()
        old,new=subject.plan_routes(self.root,8792,8793)[self.root/'nginx.conf']
        self.assertEqual(old,before)
        self.assertEqual(new.count(b':8793'),4)
        self.assertIn(other.encode(),new)
        self.assertEqual((self.root/'nginx.conf').read_bytes(),before)
        with self.assertRaisesRegex(subject.Guard,'unsupported_loopback'):
            subject.plan_routes(self.root,8792,8788)

    def test_provider_metadata_upgrade_accepts_8793_to_8794_and_preserves_test_site(self):
        other="server { server_name api-test.kanus.org; "+self.routes(8788)+" }"
        self.main(self.routes(8793),other)
        before=(self.root/'nginx.conf').read_bytes()
        old,new=subject.plan_routes(self.root,8793,8794)[self.root/'nginx.conf']
        self.assertEqual(old,before)
        self.assertEqual(new.count(b':8794'),4)
        self.assertIn(other.encode(),new)
        self.assertEqual((self.root/'nginx.conf').read_bytes(),before)
        with self.assertRaisesRegex(subject.Guard,'unsupported_loopback'):
            subject.plan_routes(self.root,8793,8788)

    def test_shared_route_refused(self):
        self.write("snippets/shared.conf", self.routes())
        self.main(
            "include snippets/shared.conf;",
            "server { server_name api-test.kanus.org; include snippets/shared.conf; }",
        )
        with self.assertRaisesRegex(subject.Guard, "shared"):
            subject.plan_routes(self.root)

    def test_config_quotes_comments_variables_and_nested_blocks(self):
        self.main(
            '# ignored } { ;\n add_header X-Text "{quoted}; # text"; '
            + self.routes()
            + 'location /other { return 200 "${host} {}"; }'
        )
        plan = subject.plan_routes(self.root)
        self.assertIn(b'"{quoted}; # text"', next(iter(plan.values()))[1])

    def test_aliases_missing_routes_and_unexpected_backend_abort(self):
        self.write(
            "nginx.conf",
            "http { server { server_name api.kanus.org alias.example; "
            + self.routes()
            + " }}",
        )
        with self.assertRaisesRegex(subject.Guard, "other_names"):
            subject.plan_routes(self.root)
        self.main("location / { return 404; }")
        with self.assertRaisesRegex(subject.Guard, "not_proven"):
            subject.plan_routes(self.root)
        self.main(self.routes(8788))
        with self.assertRaisesRegex(subject.Guard, "unexpected_api_backend"):
            subject.plan_routes(self.root)

    def test_include_cycles_outside_root_and_dynamic_include_abort(self):
        for directive in [
            "include nginx.conf;",
            "include /etc/passwd;",
            "include $config;",
        ]:
            self.main(directive)
            with self.assertRaises(subject.Guard):
                subject.plan_routes(self.root)

    def test_native_output_upgrade_accepts_8794_to_8795_and_preserves_test_site(self):
        other="server { server_name api-test.kanus.org; "+self.routes(8788)+" }"
        self.main(self.routes(8794),other)
        before=(self.root/'nginx.conf').read_bytes()
        old,new=subject.plan_routes(self.root,8794,8795)[self.root/'nginx.conf']
        self.assertEqual(old,before)
        self.assertEqual(new.count(b':8795'),4)
        self.assertIn(other.encode(),new)
        self.assertEqual((self.root/'nginx.conf').read_bytes(),before)

    def test_distribution_module_symlink_is_read_only_input(self):
        with tempfile.TemporaryDirectory() as external:
            directory = pathlib.Path(external)
            module = directory / "mod-http-example.conf"
            module.write_text("load_module modules/ngx_http_example_module.so;")
            module.chmod(0o644)
            (self.root / "module.conf").symlink_to(module)
            self.main(self.routes())
            original = (self.root / "nginx.conf").read_text()
            self.write("nginx.conf", "include module.conf; " + original)
            with patch.object(subject, "READONLY_CONFIG_DIRS", (directory,)):
                plan = subject.plan_routes(self.root)
            self.assertEqual(set(plan), {self.root / "nginx.conf"})
            self.assertEqual(
                module.read_text(), "load_module modules/ngx_http_example_module.so;"
            )

    def test_certbot_options_are_read_only_and_certificate_keys_are_not_opened(self):
        with tempfile.TemporaryDirectory() as external:
            options = pathlib.Path(external) / "options-ssl-nginx.conf"
            options.write_text(
                "ssl_session_timeout 1440m; ssl_protocols TLSv1.2 TLSv1.3; ssl_certificate_key /private/not-read.pem;"
            )
            options.chmod(0o644)
            self.main("include " + str(options) + "; " + self.routes())
            before = options.read_bytes()
            with patch.object(subject, "READONLY_CONFIG_FILES", (options,)):
                plan = subject.plan_routes(self.root)
            self.assertEqual(set(plan), {self.root / "nginx.conf"})
            self.assertEqual(options.read_bytes(), before)

    def test_supported_external_input_never_becomes_write_target(self):
        with tempfile.TemporaryDirectory() as external:
            directory = pathlib.Path(external)
            routes = directory / "routes.conf"
            routes.write_text(self.routes())
            routes.chmod(0o644)
            self.main("include " + str(routes) + ";")
            with patch.object(subject, "READONLY_CONFIG_DIRS", (directory,)):
                with self.assertRaisesRegex(
                    subject.Guard, "external_route_write_forbidden"
                ):
                    subject.plan_routes(self.root)

    def test_unknown_external_paths_and_cycles_have_distinct_safe_diagnostics(self):
        with tempfile.TemporaryDirectory() as external:
            unknown = pathlib.Path(external) / "unknown.conf"
            unknown.write_text("return 404;")
            self.main("include " + str(unknown) + ";")
            with self.assertRaises(subject.Guard) as blocked:
                subject.plan_routes(self.root)
            self.assertIn("outside_supported_paths:", str(blocked.exception))
            self.assertIn(str(unknown), str(blocked.exception))
            self.assertNotIn("return 404", str(blocked.exception))
        self.main("include nginx.conf;")
        with self.assertRaisesRegex(subject.Guard, "nginx_include_cycle:"):
            subject.plan_routes(self.root)

    def test_writable_external_configuration_is_rejected(self):
        with tempfile.TemporaryDirectory() as external:
            directory = pathlib.Path(external)
            module = directory / "module.conf"
            module.write_text("load_module modules/example.so;")
            module.chmod(0o666)
            self.main("include " + str(module) + "; " + self.routes())
            with patch.object(subject, "READONLY_CONFIG_DIRS", (directory,)):
                with self.assertRaisesRegex(
                    subject.Guard, "owner_or_permissions_invalid"
                ):
                    subject.plan_routes(self.root)

    def test_inline_credentials_not_copied_to_backups(self):
        # Public dummy string only; no real credential.
        self.main(
            self.routes()
            + 'proxy_set_header Authorization "Bearer PUBLIC_TEST_VECTOR";'
        )
        with self.assertRaisesRegex(subject.Guard, "inline_credential"):
            subject.plan_routes(self.root)

    def test_multiple_file_offsets_replace_without_drift(self):
        self.write("snippets/a.conf", self.routes())
        self.write(
            "snippets/b.conf",
            "location /v1/chat { proxy_pass http://127.0.0.1:8790/v1/chat; }",
        )
        self.main("include snippets/*.conf;")
        plan = subject.plan_routes(self.root)
        self.assertEqual(len(plan), 2)
        self.assertIn(
            b"127.0.0.1:8791/v1/chat;", plan[self.root / "snippets/b.conf"][1]
        )

    def test_malformed_configs_rejected(self):
        for text in ["server {", "}", "foo", 'foo "unclosed;', "foo { bar }"]:
            with self.assertRaises(subject.Guard):
                subject.parse(text)

    def test_rollback_restores_only_our_changes_and_preserves_concurrent_edits(self):
        path = self.root / "route.conf"
        path.write_bytes(b"old-route")
        st = path.stat()
        saved = {path: (b"old-route", b"new-route", st)}
        path.write_bytes(b"new-route")
        self.assertTrue(subject.rollback_routes(saved, [path]))
        self.assertEqual(path.read_bytes(), b"old-route")
        path.write_bytes(b"human-change")
        self.assertFalse(subject.rollback_routes(saved, [path]))
        self.assertEqual(path.read_bytes(), b"human-change")

    def test_atomic_route_write_preserves_mode_and_exact_bytes(self):
        path = self.root / "atomic.conf"
        path.write_bytes(b"previous")
        st = path.stat()
        subject.atomic_write(path, b"next", 0o600, st.st_uid, st.st_gid)
        self.assertEqual(path.read_bytes(), b"next")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.root.glob(".kanus-route-*")), [])


if __name__ == "__main__":
    unittest.main()
