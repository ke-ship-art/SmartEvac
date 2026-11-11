"""Build a portable console engine from hash-verified official runtime assets."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from safeflow.application.experiment import atomic_write, implementation_hash
from safeflow.storage.codec import dumps


def verified_asset(directory, description):
    path = directory / description["filename"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != description["sha256"]:
        raise ValueError(f"运行时文件摘要不一致 {path}")
    return path


def prepare_tkinter(stage):
    import tkinter
    if sys.version_info[:3] != (3, 14, 5):
        raise ValueError("动态演示运行库需要本机 Python 3.14.5")
    source = Path(sys.base_prefix)
    runtime = stage / "runtime"
    files = []
    for directory, destination in ((source / "Lib/tkinter", runtime / "Lib/tkinter"),
                                   *[(source / "tcl" / name, runtime / "tcl" / name)
                                     for name in ("tcl8", "tcl8.6", "tk8.6")]):
        shutil.copytree(directory, destination, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        files.extend(path for path in destination.rglob("*") if path.is_file())
    for filename in ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "zlib1.dll"):
        target = runtime / filename
        shutil.copy2(source / "DLLs" / filename, target)
        files.append(target)
    license_path = runtime / "tcl/LICENSE-TCL.txt"
    shutil.copy2(ROOT / "third-party/TCL-LICENSE.txt", license_path)
    files.append(license_path)
    atomic_write(stage / "tkinter-runtime.json", dumps({
        "source": "Local Python 3.14.5 installation, original files",
        "python": "3.14.5", "tcl": tkinter.Tcl().eval("info patchlevel"),
        "files": {path.relative_to(stage).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                  for path in sorted(files)},
    }))


def prepare_runtime(stage, assets):
    manifest = json.loads((ROOT / "scripts/runtime-assets.json").read_text(encoding="utf-8"))
    runtime = stage / "runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(verified_asset(assets, manifest["python"])) as archive:
        archive.extractall(runtime)
    packages = runtime / "Lib/site-packages"
    packages.mkdir(parents=True, exist_ok=True)
    wheels = stage / "wheelhouse"
    wheels.mkdir(exist_ok=True)
    for description in manifest["wheels"]:
        source = verified_asset(assets / "wheels", description)
        shutil.copy2(source, wheels / source.name)
        with zipfile.ZipFile(source) as archive:
            archive.extractall(packages)
    for description in manifest.get("app_local", ()):
        data = (packages / description["member"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != description["sha256"]:
            raise ValueError("应用本地运行库摘要不一致")
        (runtime / description["filename"]).write_bytes(data)
    (runtime / "python314._pth").write_text(
        "python314.zip\n.\nLib\nLib/site-packages\n../src\n../experiments\nimport site\n", encoding="utf-8")
    prepare_tkinter(stage)
    atomic_write(stage / "runtime-assets.json", dumps(manifest))


def copy_source(stage):
    for directory in ("src", "tests", "scripts", "scenarios", "docs", "experiments", "third-party"):
        for path in sorted((ROOT / directory).rglob("*")):
            relative = path.relative_to(ROOT)
            if not path.is_file() or "__pycache__" in relative.parts:
                continue
            if relative.parts[:2] == ("experiments", "output"):
                continue
            if path.suffix not in (".py", ".json", ".md", ".csv", ".zip", ".txt", ".gz", ".bz2", ".npz", ".dll", ".cpp"):
                continue
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    for pattern in ("*.md", "*.cmd", "*.toml", "*.lock"):
        for path in ROOT.glob(pattern):
            shutil.copy2(path, stage / path.name)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", default=str(ROOT / ".cache"))
    parser.add_argument("--stage", default=str(ROOT / ".cache/delivery-stage/SmartEvacEngine"))
    parser.add_argument("--output", default=str(ROOT / "dist/SmartEvacEngine-Windows-x64.zip"))
    parser.add_argument("--runtime-only", action="store_true")
    parser.add_argument("--stage-only", action="store_true")
    args = parser.parse_args()
    stage = Path(args.stage).resolve()
    if not stage.is_relative_to(ROOT / ".cache"):
        raise ValueError("构建暂存目录必须位于本项目 .cache 中")
    stage.mkdir(parents=True, exist_ok=True)
    prepare_runtime(stage, Path(args.assets))
    if args.runtime_only:
        print(stage)
        return
    code_hash = implementation_hash()
    copy_source(stage)
    files = {path.relative_to(stage).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
             for path in sorted(stage.rglob("*")) if path.is_file() and "__pycache__" not in path.parts
             and path.name != "delivery-manifest.json" and "output" not in path.relative_to(stage).parts}
    atomic_write(stage / "delivery-manifest.json", dumps({
        "engine_source_hash": code_hash, "platform": "Windows-x64", "python": "3.14.5",
        "files": files, "launch": "启动演示.cmd", "self_check": "自检引擎.cmd",
    }))
    if args.stage_only:
        print(stage)
        return
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name in [*files, "delivery-manifest.json"]:
                archive.write(stage / name, f"SmartEvacEngine/{name}")
        if implementation_hash() != code_hash:
            raise ValueError("构建期间引擎源代码发生变化")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    atomic_write(output.with_suffix(".sha256.txt"), hashlib.sha256(output.read_bytes()).hexdigest() + "\n")
    print(output)


if __name__ == "__main__":
    main()
