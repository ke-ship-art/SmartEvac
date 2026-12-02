# -*- mode: python ; coding: utf-8 -*-
import hashlib
import json
from pathlib import Path
from PyInstaller.utils.hooks import copy_metadata, collect_dynamic_libs

root = Path(SPECPATH).parent
src_root = root / 'src' / 'safeflow'
digest = hashlib.sha256()
hash_paths = [
    path for path in src_root.rglob('*.py')
    if 'ui' not in path.relative_to(src_root).parts
] + list(src_root.glob('continuous/native/library.json'))
for path in sorted(hash_paths):
    digest.update(path.relative_to(src_root).as_posix().encode('utf-8') + b'\0')
    digest.update(path.read_bytes())
active_engine_hash = digest.hexdigest()

desktop_modules = [
    'demo_support', 'demo_trajectory', 'demo_playback', 'desktop_live',
    'native_compat', 'profile_desktop', 'check_scene_switches', 'check_strategy_matrix',
]
desktop_scripts = [(str(root / 'scripts' / f'{module}.py'), 'scripts') for module in desktop_modules]
scenarios = root / 'scenarios'
playback = scenarios / 'continuous/playback'
# Preserve historical trajectories in the repo, but only bundle the active engine_hash caches.
scenario_data = [
    (str(file), str(Path('scenarios') / file.parent.relative_to(scenarios)))
    for file in scenarios.rglob('*')
    if file.is_file() and not file.is_relative_to(playback)
]
bundled_playback = 0
for manifest in sorted(playback.glob('*/manifest.json')):
    record = json.loads(manifest.read_text(encoding='utf-8'))
    if record.get('schema_version') != 2 or record.get('engine_hash') != active_engine_hash:
        continue
    arrays = record['arrays']
    if Path(arrays).name != arrays:
        raise ValueError(f'Invalid playback data file: {manifest}')
    destination = str(Path('scenarios') / manifest.parent.relative_to(scenarios))
    scenario_data.extend([(str(manifest), destination), (str(manifest.with_name(arrays)), destination)])
    bundled_playback += 1
if bundled_playback != 30:
    raise RuntimeError(f'Expected 30 active playback caches for {active_engine_hash}, found {bundled_playback}')

a = Analysis(
    [str(root / 'desktop.py')], pathex=[str(root / 'src'),str(root/'scripts')],
    binaries=collect_dynamic_libs('jupedsim'), datas=[(str(root/'src/safeflow'),'safeflow'),
                        (str(root/'docs/engine-release-status.json'),'docs')]
                        +desktop_scripts+scenario_data+copy_metadata('jupedsim')+copy_metadata('shapely')+copy_metadata('numpy'),
    hiddenimports=desktop_modules, hookspath=[], hooksconfig={},
    runtime_hooks=[],
    excludes=['PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
              'PySide6.QtPdf', 'PySide6.QtQml'],
    noarchive=False, optimize=0,
)
# Qt 6.12 uses the Windows system ICU API (unversioned ucnv_* exports).
# The authoring Python runtime may contain a different icuuc.dll (ICU 78,
# versioned exports). PyInstaller can incorrectly collect that DLL through PATH.
# Do not shadow Windows' system library with this incompatible private copy.
a.binaries = [entry for entry in a.binaries if entry[0].lower() != 'icuuc.dll']
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='SafeFlow',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=True,
          console=False, disable_windowed_traceback=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=True,
               upx_exclude=[], name='SafeFlow')
