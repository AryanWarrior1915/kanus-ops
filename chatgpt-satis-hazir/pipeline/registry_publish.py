"""Relay an already-built image via the shell's HTTPS client, without daemon changes.
The native gcloud credential helper is reused; no raw credential file is created.
"""

import hashlib, io, json, os, pathlib, re, shutil, tarfile, tempfile, urllib.request

CRANE_RELEASE = "https://github.com/google/go-containerregistry/releases/download/v0.22.1/go-containerregistry_Linux_x86_64.tar.gz"
CRANE_ARCHIVE_SHA = "0ab7a1d6932a213aed964ce97666c3077fe691c8606413674a8b3e0b9ec4cda0"
CRANE_BINARY_SHA = "8e75c326adb43b053cfd78b9b987663f8f4fe4557f4d3915905643f25c730992"


class PublishError(Exception):
    pass


def install_client(folder):
    if os.uname().machine != "x86_64":
        raise PublishError("registry_client_requires_linux_amd64")
    with urllib.request.urlopen(CRANE_RELEASE, timeout=60) as response:
        payload = response.read((32 << 20) + 1)
    if hashlib.sha256(payload).hexdigest() != CRANE_ARCHIVE_SHA:
        raise PublishError("registry_client_archive_hash_mismatch")
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as package:
        for name in ("crane", "LICENSE"):
            member = package.getmember(name)
            if not member.isfile() or member.size > 64 << 20:
                raise PublishError("registry_client_member_invalid")
            body = package.extractfile(member).read((64 << 20) + 1)
            if name == "crane" and hashlib.sha256(body).hexdigest() != CRANE_BINARY_SHA:
                raise PublishError("registry_client_binary_hash_mismatch")
            path = pathlib.Path(folder) / name
            path.write_bytes(body)
            path.chmod(0o755 if name == "crane" else 0o644)
    return str(pathlib.Path(folder) / "crane")


def inspect_built_image(raw):
    records = json.loads(raw)
    if len(records) != 1:
        raise PublishError("built_image_not_unique")
    image = records[0]
    identifier = image.get("Id", "")
    if (
        not re.fullmatch(r"sha256:[0-9a-f]{64}", identifier)
        or image.get("Os") != "linux"
        or image.get("Architecture") != "amd64"
    ):
        raise PublishError("built_image_identity_not_verified")
    # Runtime Cloud Run environment must never be baked into a new image archive.
    for item in image.get("Config", {}).get("Env", []):
        key, separator, value = item.partition("=")
        if (
            separator
            and value
            and re.search(
                r"(?i)(password|passwd|secret|token|private_key|api_key)", key
            )
        ):
            raise PublishError("sensitive_image_environment_refused")
    size = image.get("Size")
    if type(size) is not int or not 0 < size <= 2 << 30:
        raise PublishError("built_image_export_size_not_verified")
    return identifier, size


def verify_archive(path, expected):
    with tarfile.open(path, mode="r:") as archive:
        member = archive.getmember("manifest.json")
        if not member.isfile() or member.size > 1 << 20:
            raise PublishError("image_archive_manifest_bounds")
        manifests = json.load(archive.extractfile(member))
        if not isinstance(manifests, list) or len(manifests) != 1:
            raise PublishError("image_archive_not_single_image")
        config = archive.getmember(manifests[0]["Config"])
        if not config.isfile() or config.size > 4 << 20:
            raise PublishError("image_archive_config_bounds")
        config_body = archive.extractfile(config).read()
        digest = "sha256:" + hashlib.sha256(config_body).hexdigest()
        if digest == expected:
            return digest
        # Containerd-backed Docker can use an OCI index/manifest as image ID.
        # Prove its hash-linked chain to this exact config; never ignore mismatch.
        visited = set()

        def links_to_config(descriptor_digest, depth=0):
            if (
                not re.fullmatch(r"sha256:[0-9a-f]{64}", descriptor_digest)
                or depth > 4
                or len(visited) >= 32
            ):
                return False
            if descriptor_digest in visited:
                return False
            visited.add(descriptor_digest)
            try:
                member = archive.getmember("blobs/sha256/" + descriptor_digest[7:])
            except KeyError:
                return False
            if not member.isfile() or member.size > 1 << 20:
                return False
            raw = archive.extractfile(member).read()
            if "sha256:" + hashlib.sha256(raw).hexdigest() != descriptor_digest:
                return False
            node = json.loads(raw)
            if not isinstance(node, dict):
                return False
            descriptor = node.get("config", {})
            if descriptor.get("digest") == digest and descriptor.get("size") == len(
                config_body
            ):
                return True
            children = node.get("manifests", [])
            if not isinstance(children, list) or len(children) > 16:
                return False
            for child in children:
                platform = child.get("platform", {})
                if platform and (platform.get("os"), platform.get("architecture")) != (
                    "linux",
                    "amd64",
                ):
                    continue
                if links_to_config(child.get("digest", ""), depth + 1):
                    return True
            return False

        if not links_to_config(expected):
            names = set(archive.getnames())
            print(
                json.dumps(
                    {
                        "image_archive_identity": "BLOCKED",
                        "config_digest_matches_inspected_id": False,
                        "inspected_digest_blob_present": "blobs/sha256/" + expected[7:]
                        in names,
                        "oci_index_present": "index.json" in names,
                        "verified_descriptor_nodes": len(visited),
                        "raw_config": "suppressed",
                    }
                ),
                flush=True,
            )
            raise PublishError("image_archive_config_identity_mismatch")
        return digest


def publish(image, environment, execute, client=None):
    identifier, size = inspect_built_image(
        execute(["docker", "image", "inspect", image], environment=environment)
    )
    with tempfile.TemporaryDirectory(prefix="kanus-registry-relay-") as folder:
        if shutil.disk_usage(folder).free < size + (128 << 20):
            raise PublishError("insufficient_temporary_image_export_space")
        crane = client or install_client(folder)
        archive = pathlib.Path(folder) / "built-image.tar"
        execute(
            ["docker", "image", "save", "--output", str(archive), image],
            timeout=600,
            environment=environment,
        )
        if not archive.is_file() or archive.stat().st_size > size + (128 << 20):
            raise PublishError("image_archive_export_bounds")
        exported_config = verify_archive(archive, identifier)
        execute(
            [crane, "push", str(archive), image], timeout=600, environment=environment
        )
        # A successful command alone is insufficient: compare the published image
        # config digest with the exact Docker image that was inspected/exported.
        manifest = json.loads(
            execute([crane, "manifest", image], timeout=60, environment=environment)
        )
        if manifest.get("config", {}).get("digest") != exported_config:
            raise PublishError("published_image_config_identity_mismatch")
        print(
            json.dumps(
                {
                    "registry_publication": "VERIFIED",
                    "method": "shell_https_client",
                    "image_config_identity_matches": True,
                    "inspected_identity_kind": (
                        "config"
                        if exported_config == identifier
                        else "verified OCI descriptor chain"
                    ),
                    "daemon_configuration_changed": False,
                    "tls_verification_disabled": False,
                    "credentials": "existing gcloud helper only",
                }
            ),
            flush=True,
        )
