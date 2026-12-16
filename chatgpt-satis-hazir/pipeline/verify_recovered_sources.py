"""Verify published source snapshots; never contact or deploy to a service."""
import hashlib, json, pathlib

ROOT = pathlib.Path(__file__).resolve().parent
SOURCE = '2a42959fbc4d4bd46c9033507190ce4c307188ee02476555d0dea231a0796647'
BINARY = 'kanus-model-pipeline-linux-amd64'
BINARY_SHA = 'e37750a434dd3515f14673394e00ee463a3766c262c7d00b846d46b6dd8c6a4e'
VPS_SUMS_SHA = 'add5b048a4d1cafc71cb41f0f3fd61e1ddd06009abdfe96fd370c3a3e2c63405'

def digest(data):
    return hashlib.sha256(data).hexdigest()

def safe_file(root, name):
    relative = pathlib.PurePosixPath(name)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('unsafe snapshot path')
    path = root.joinpath(*relative.parts)
    if any(p.is_symlink() for p in [path, *path.parents] if p.is_relative_to(root)):
        raise ValueError('snapshot symlink rejected')
    return path

def verify(root=ROOT):
    manifest = json.loads((root/'bundle-manifest.json').read_bytes())
    if manifest['source_sha256'] != SOURCE:
        raise ValueError('cloud source identity mismatch')
    content = []
    for name, expected in sorted(manifest['files'].items()):
        body = safe_file(root, name).read_bytes()
        if digest(body) != expected:
            raise ValueError('cloud file digest mismatch: '+name)
        content.append(name.encode()+b'\0'+body+b'\0')
    if digest(b''.join(content)) != SOURCE:
        raise ValueError('cloud aggregate identity mismatch')
    sums = (root/'SHA256SUMS.txt').read_bytes()
    if digest(sums) != VPS_SUMS_SHA:
        raise ValueError('VPS checksum list mismatch')
    binary_present = False
    for line in sums.decode().splitlines():
        expected, name = line.split('  ', 1)
        path = safe_file(root, name)
        if name == BINARY and not path.exists():
            continue
        if digest(path.read_bytes()) != expected:
            raise ValueError('VPS file digest mismatch: '+name)
        if name == BINARY:
            binary_present = True
    vps = json.loads((root/'config-vps-manifest.json').read_bytes())
    expected = {'cloud_source_sha256':SOURCE, 'binary':BINARY, 'binary_sha256':BINARY_SHA,
                'provider_start_guard':True, 'daily_runtime_enforced':False,
                'daily_starts_enforced':False, 'max_uptime':3600, 'idle':600,
                'request_window_seconds':1200, 'cloud_http_timeout_seconds':1800,
                'counter_reset':False}
    if any(type(vps.get(k)) is not type(v) or vps[k] != v for k,v in expected.items()):
        raise ValueError('VPS policy/source mismatch')
    return {'cloud_source_sha256':SOURCE, 'cloud_files_verified':len(manifest['files']),
            'vps_source_checksums_verified':True,
            'transport_artifact':'VERIFIED' if binary_present else 'NOT_MATERIALIZED',
            'live_deployment_sent':False, 'full_desktop_source_recovered':False}

if __name__ == '__main__':
    print(json.dumps(verify(), indent=2))
