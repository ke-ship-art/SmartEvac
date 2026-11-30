"""Preserve the installed distributions' license/notice files with the bundle."""
import importlib.metadata as metadata
import shutil
import sys
from pathlib import Path

target = Path(sys.argv[1])/'THIRD_PARTY_LICENSES'
target.mkdir(parents=True, exist_ok=True)
summary = ['# Installed dependency notices', '', 'Generated from the build environment metadata.', '']
for name in ['numpy', 'shapely', 'jupedsim', 'Deprecated', 'wrapt', 'pyqtgraph', 'PySide6', 'PySide6_Essentials',
             'PySide6_Addons', 'shiboken6', 'PyInstaller']:
    dist = metadata.distribution(name)
    summary.append(f'- {dist.metadata["Name"]} {dist.version}')
    for file in dist.files or ():
        if any(token in file.name.upper() for token in ('LICENSE', 'COPYING', 'NOTICE')):
            source = Path(dist.locate_file(file))
            if source.is_file():
                dest = target/name/str(file)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
(target/'INDEX.md').write_text('\n'.join(summary), encoding='utf-8')
