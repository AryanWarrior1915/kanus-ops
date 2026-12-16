import hashlib, io, json, pathlib, tarfile, tempfile, unittest
from unittest.mock import patch
import registry_publish as subject


class RegistryPublishTests(unittest.TestCase):
    def image(self, **updates):
        value = {
            "Id": "sha256:" + "a" * 64,
            "Os": "linux",
            "Architecture": "amd64",
            "Size": 1024,
            "Config": {"Env": ["PORT=8080"]},
        }
        value.update(updates)
        return json.dumps([value])

    def test_built_image_identity_and_public_configuration_are_verified(self):
        self.assertEqual(
            subject.inspect_built_image(self.image()), ("sha256:" + "a" * 64, 1024)
        )
        for changes in [
            {"Id": "unverified"},
            {"Architecture": "arm64"},
            {"Os": "windows"},
            {"Size": 0},
        ]:
            with self.assertRaises(subject.PublishError):
                subject.inspect_built_image(self.image(**changes))

    def test_sensitive_runtime_environment_is_refused_before_export(self):
        raw = self.image(Config={"Env": ["US_LICENSE_SECRET=PUBLIC_INVALID_FIXTURE"]})
        with patch.object(subject, "install_client") as download:
            with self.assertRaisesRegex(
                subject.PublishError, "sensitive_image_environment_refused"
            ):
                subject.publish("PUBLIC_FIXTURE_IMAGE", {}, lambda *a, **k: raw)
            download.assert_not_called()

    def test_changed_image_archive_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "image.tar"
            config = b'{"config":{"Env":["PORT=8080"]}}'
            with tarfile.open(path, "w") as archive:
                for name, data in [
                    ("manifest.json", b'[{"Config":"config.json"}]'),
                    ("config.json", config),
                ]:
                    info = tarfile.TarInfo(name)
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
            subject.verify_archive(path, "sha256:" + hashlib.sha256(config).hexdigest())
            with self.assertRaisesRegex(subject.PublishError, "identity_mismatch"):
                subject.verify_archive(path, "sha256:" + "a" * 64)

    def test_unverified_client_archive_is_not_installed(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(
            subject.urllib.request, "urlopen", return_value=io.BytesIO(b"bad fixture")
        ):
            with self.assertRaisesRegex(subject.PublishError, "archive_hash_mismatch"):
                subject.install_client(folder)
            self.assertFalse((pathlib.Path(folder) / "crane").exists())

    def oci_archive(self, path, tamper=False, architecture="amd64"):
        config = b'{"architecture":"amd64","os":"linux","config":{},"rootfs":{"type":"layers","diff_ids":[]}}'
        config_digest = "sha256:" + hashlib.sha256(config).hexdigest()
        manifest = json.dumps(
            {
                "schemaVersion": 2,
                "config": {"digest": config_digest, "size": len(config)},
                "layers": [],
            }
        ).encode()
        manifest_digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
        index = json.dumps(
            {
                "schemaVersion": 2,
                "manifests": [
                    {
                        "digest": manifest_digest,
                        "platform": {"os": "linux", "architecture": architecture},
                    }
                ],
            }
        ).encode()
        index_digest = "sha256:" + hashlib.sha256(index).hexdigest()
        members = {
            "config.json": config,
            "manifest.json": b'[{"Config":"config.json","Layers":[]}]',
            "blobs/sha256/"
            + manifest_digest[7:]: manifest
            + (b"changed" if tamper else b""),
            "blobs/sha256/" + index_digest[7:]: index,
        }
        with tarfile.open(path, "w") as archive:
            for name, body in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(body)
                archive.addfile(info, io.BytesIO(body))
        return index_digest, config_digest

    def test_oci_image_index_must_hash_link_to_the_exported_platform_config(self):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "image.tar"
            index_digest, config_digest = self.oci_archive(path)
            self.assertEqual(subject.verify_archive(path, index_digest), config_digest)

    def test_tampered_oci_metadata_or_other_platform_never_passes(self):
        for tamper, architecture in [(True, "amd64"), (False, "arm64")]:
            with tempfile.TemporaryDirectory() as folder:
                path = pathlib.Path(folder) / "image.tar"
                index_digest, _ = self.oci_archive(path, tamper, architecture)
                with self.assertRaisesRegex(subject.PublishError, "identity_mismatch"):
                    subject.verify_archive(path, index_digest)


if __name__ == "__main__":
    unittest.main()
