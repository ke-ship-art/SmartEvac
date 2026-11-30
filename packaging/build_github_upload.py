"""Assemble the exact R6.2 GitHub snapshot without committing or pushing."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import zipfile

ROOT=Path(__file__).resolve().parents[1]
FORBIDDEN={'.git','.venv','.cache','.pytest_cache','__pycache__','build','dist','.codex','.agents','.idea','.vscode','.aws','.ssh'}

def fingerprint(root,include_ui):
    paths=[p for p in root.rglob('*.py') if include_ui or 'ui' not in p.relative_to(root).parts]
    paths+=list(root.glob('continuous/native/library.json'))
    digest=hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.relative_to(root).as_posix().encode('utf8')+b'\0');digest.update(path.read_bytes())
    return digest.hexdigest()

def public_document(path,data):
    if path.suffix not in ('.md','.json') or (path.parts[0]!='docs' and path.name!='README.md'):
        return data
    text=data.decode('utf-8-sig')
    if path.suffix=='.json':
        def clean(value):
            if isinstance(value,dict):return {k:('<development-machine>' if k.lower() in ('hostname','computer_name') else clean(v)) for k,v in value.items()}
            if isinstance(value,list):return [clean(v) for v in value]
            if isinstance(value,str):return re.sub(r'[A-Za-z]:[\\/]+Users[\\/]+[^\\/\r\n]+',lambda _: '<local-user>',value)
            return value
        return (json.dumps(clean(json.loads(text)),ensure_ascii=False,indent=2)+'\n').encode('utf8')
    text=re.sub(r'[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s\r\n]+',lambda _: '<local-user>',text)
    return text.encode('utf8')

def main():
    record=json.loads((ROOT/'docs/desktop-r62-verification.json').read_text(encoding='utf8'))
    assert fingerprint(ROOT/'src/safeflow',False)==record['engine_hash'],'R6.2 engine files changed'
    assert fingerprint(ROOT/'src/safeflow',True)==record['source_hash'],'R6.2 source files changed'
    keys={row['key'] for row in record['trajectory_inventory']};assert len(keys)==30
    destination=ROOT/'dist'/f'github-upload-r62-{time.strftime("%Y%m%d-%H%M%S")}'/'SmartEvac'
    destination.mkdir(parents=True,exist_ok=False)
    if (ROOT/'.git').exists():
        names=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','-z'],cwd=ROOT).decode('utf8').split('\0')
        base=subprocess.check_output(['git','rev-parse','origin/main'],cwd=ROOT,text=True).strip()
    else:
        names=[p.relative_to(ROOT).as_posix() for p in ROOT.rglob('*') if p.is_file()];base='6f0e895'
    selected=[]
    for name in names:
        if not name:continue
        path=Path(name)
        if any(part in FORBIDDEN or part.endswith('.egg-info') for part in path.parts):continue
        if path.suffix in ('.pyc','.pyo') or name.startswith('experiments/output/'):continue
        if name=='repository-upload-manifest.json' or name=='SafeFlow.spec':continue
        if path.name.startswith('.env') and path.name!='.env.example':continue
        if name.startswith('scenarios/continuous/playback/') and path.parts[3] not in keys:continue
        source=ROOT/path
        if not source.is_file() or source.is_symlink():continue
        assert source.stat().st_size<25*1024**2,f'Browser upload limit: {name}'
        target=destination/path;target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(public_document(path,source.read_bytes()));selected.append(path)
    for key in keys:
        folder=destination/'scenarios/continuous/playback'/key
        data=json.loads((folder/'manifest.json').read_text(encoding='utf8'))
        assert data['schema_version']==2 and data['engine_hash']==record['engine_hash'] and data['key']==key
        arrays=folder/data['arrays'];assert arrays.parent==folder
        assert hashlib.sha256(arrays.read_bytes()).hexdigest()==data['arrays_sha256']
    assert fingerprint(destination/'src/safeflow',False)==record['engine_hash']
    assert fingerprint(destination/'src/safeflow',True)==record['source_hash']
    inventory={}
    for path in sorted(selected):
        file=destination/path
        with file.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        inventory[path.as_posix()]={'bytes':file.stat().st_size,'sha256':digest}
    summary={'desktop_version':'R6.2','engine_version':'0.7.0','upstream_reference':base,'source_hash':record['source_hash'],'engine_hash':record['engine_hash'],'playback_combinations':30,'total_file_bytes':sum(d['bytes'] for d in inventory.values()),'max_file_bytes':max(d['bytes'] for d in inventory.values()),'excluded':'local environments, git metadata, generated builds, obsolete playback caches','public_docs':'local user paths and hostnames anonymized; runtime source and raw numeric evidence unchanged','files':inventory}
    (destination/'repository-upload-manifest.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    subprocess.check_call([sys.executable,str(destination/'packaging/verify_github_upload.py')],cwd=destination)
    archive=ROOT.parent/'SmartEvac_GitHub上传包_R6.2.zip'
    with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for path in sorted(destination.rglob('*')):
            if path.is_file():z.write(path,path.relative_to(destination.parent).as_posix())
    with zipfile.ZipFile(archive) as z:assert z.testzip() is None
    with archive.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    archive.with_suffix('.zip.sha256').write_text(f'{digest}  {archive.name}\n',encoding='utf8')
    print(json.dumps({'archive':str(archive),'directory':str(destination),'files':len(inventory)+1,'archive_bytes':archive.stat().st_size,'max_file_mib':summary['max_file_bytes']/1024**2,'sha256':digest},ensure_ascii=True),flush=True)

if __name__=='__main__':main()
