"""Retrieve the pinned public Linux transport artifact; do not execute it."""
import argparse, hashlib, io, json, os, pathlib, stat, tempfile, urllib.request, zipfile
from verify_recovered_sources import ROOT, BINARY, BINARY_SHA, verify

URL = 'https://kanus.org/downloads/kanus-provider-guard-vps-072c2ceb87d7.zip'
ARCHIVE_SHA = '072c2ceb87d7d6504c64b836c4926e2c9794a166bd6ce11da80bb5b90f0869b0'

def retrieve(archive=None):
    verify()
    target = ROOT/BINARY
    if target.is_symlink():
        raise ValueError('transport symlink rejected')
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != BINARY_SHA:
            raise ValueError('existing transport differs; no overwrite')
        return {'transport_artifact':'ALREADY_VERIFIED','executed':False}
    if archive is None:
        with urllib.request.urlopen(URL, timeout=40) as response:
            body = response.read(16777217)
    else:
        if archive.stat().st_size > 16777216:
            raise ValueError('archive bounds')
        body = archive.read_bytes()
    if hashlib.sha256(body).hexdigest() != ARCHIVE_SHA:
        raise ValueError('archive digest mismatch')
    with zipfile.ZipFile(io.BytesIO(body)) as package:
        entries = [x for x in package.infolist() if x.filename == BINARY]
        if len(entries) != 1 or entries[0].file_size > 16777216 or stat.S_ISLNK(entries[0].external_attr >> 16):
            raise ValueError('transport entry bounds')
        binary = package.read(BINARY)
    if hashlib.sha256(binary).hexdigest() != BINARY_SHA:
        raise ValueError('transport digest mismatch')
    if binary[:6] != b'\x7fELF\x02\x01' or int.from_bytes(binary[18:20], 'little') != 62:
        raise ValueError('expected Linux x86_64 ELF')
    with tempfile.NamedTemporaryFile(dir=ROOT, prefix='.transport-', delete=False) as temp:
        temporary = pathlib.Path(temp.name)
        try:
            temp.write(binary); temp.flush(); os.fsync(temp.fileno()); os.fchmod(temp.fileno(), 0o755)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.link(temporary, target)  # Exclusive publication; never replace another file.
    finally:
        temporary.unlink(missing_ok=True)
    verify()
    return {'transport_artifact':'VERIFIED','sha256':BINARY_SHA,'executed':False,
            'model_request_sent':False,'provider_action_sent':False}

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--from-archive', type=pathlib.Path)
    args = parser.parse_args()
    print(json.dumps(retrieve(args.from_archive), indent=2))
