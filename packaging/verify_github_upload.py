"""Verify an extracted repository upload using only Python's standard library."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def verify(root=ROOT):
    root=Path(root).resolve()
    manifest=json.loads((root/'repository-upload-manifest.json').read_text(encoding='utf8'))
    failures=[]
    for name,description in manifest['files'].items():
        path=(root/name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            failures.append(f'missing or unsafe: {name}');continue
        if path.stat().st_size!=description['bytes']:
            failures.append(f'size mismatch: {name}');continue
        with path.open('rb') as stream:actual=hashlib.file_digest(stream,'sha256').hexdigest()
        if actual!=description['sha256']:failures.append(f'checksum mismatch: {name}')
    if failures:raise SystemExit('\n'.join(failures))
    print(f"Verified {len(manifest['files'])} files; {manifest['playback_combinations']} playback combinations; {manifest['total_file_bytes']} bytes.")
    return manifest

if __name__=='__main__':verify()
