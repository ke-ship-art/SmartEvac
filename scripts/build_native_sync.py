"""Rebuild the project-local JuPedSim sync DLL from bundled, pinned sources."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_SHA = "a61ebf4f535474c0e9838bea98f0996f58d87bfc8a5ddb0ca60fb01816a7ec44"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, default=ROOT / ".cache/native-sync-rebuild")
    args = parser.parse_args()
    stage = args.stage.resolve()
    if sys.platform != "win32" or not stage.is_relative_to(ROOT / ".cache"):
        raise ValueError("原生构建需在 Windows 中进行，暂存目录必须位于项目 .cache 内")
    locator = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft Visual Studio/Installer/vswhere.exe"
    locations = subprocess.check_output([str(locator), "-latest", "-products", "*", "-requires",
        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property", "installationPath", "-utf8"], encoding="utf-8").splitlines()
    if not locations:
        raise RuntimeError("未找到现有 Visual Studio C++ 编译工具；本脚本不会安装软件")
    tools = Path(locations[0])
    cmake = tools / "Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin/cmake.exe"
    ninja = tools / "Common7/IDE/CommonExtensions/Microsoft/CMake/Ninja/ninja.exe"
    vcvars = tools / "VC/Auxiliary/Build/vcvars64.bat"
    if not all(path.is_file() for path in (cmake, ninja, vcvars)):
        raise RuntimeError("现有编译工具缺少 CMake、Ninja 或 x64 环境入口")
    archive = ROOT / "third-party/sources/jupedsim-1.4.2.tar.gz"
    if hashlib.sha256(archive.read_bytes()).hexdigest() != ARCHIVE_SHA:
        raise ValueError("上游源码包摘要不一致")
    stage.mkdir(parents=True, exist_ok=True)
    source = stage / "source/jupedsim-1.4.2"
    if not source.exists():
        with tarfile.open(archive) as package:
            package.extractall(stage / "source", filter="data")
    cmake_file = source / "CMakeLists.txt"
    cmake_file.write_text(cmake_file.read_text(encoding="utf-8").replace(
        "$<$<CXX_COMPILER_ID:MSVC>:/MP>", "$<$<CXX_COMPILER_ID:MSVC>:/MP1>"), encoding="utf-8")
    patch_path = ROOT / "third-party/safeflow-jupedsim-sync/sync_api.cpp"
    patch = patch_path.read_text(encoding="utf-8")
    target = source / "libjupedsim/src/simulation.cpp"
    original = target.read_text(encoding="utf-8").split("// SmartEvac feasibility extension")[0]
    target.write_text(original.rstrip() + "\n\n" + patch, encoding="utf-8")
    build = stage / "build"
    for path in (cmake, ninja, vcvars, source, build, Path(sys.executable)):
        if any(character in str(path) for character in ('"', '%', '\n', '\r')):
            raise ValueError("构建路径包含不支持的命令行字符")
    batch = stage / "build.cmd"
    batch.write_text(f'''@echo off
setlocal
set VSLANG=1033
call "{vcvars}" >nul
if errorlevel 1 exit /b 1
"{cmake}" -S "{source}" -B "{build}" -G Ninja "-DCMAKE_MAKE_PROGRAM={ninja}" -DCMAKE_BUILD_TYPE=Release -DCMAKE_TRY_COMPILE_CONFIGURATION=Release "-DCMAKE_CXX_FLAGS_DEBUG=/Z7 /Ob0 /Od /RTC1" "-DPython_EXECUTABLE={sys.executable}" -DBUILD_TESTS=OFF -DBUILD_BENCHMARKS=OFF
if errorlevel 1 exit /b 1
"{cmake}" --build "{build}" --target jupedsim --parallel 2
exit /b %errorlevel%
''', encoding="utf-8")
    subprocess.run(["cmd.exe", "/d", "/c", str(batch)], check=True, cwd=ROOT)
    binary = build / "bin/jupedsim.dll"
    directory = ROOT / "src/safeflow/continuous/native"
    manifest = json.loads((directory / "library.json").read_text(encoding="utf-8"))
    manifest.update(sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                    source_patch_sha256=hashlib.sha256(patch_path.read_bytes()).hexdigest(),
                    configuration="MSVC, Release, C++20, IPO, no GMP; continuous-v3 direction-reset compatibility")
    temporary = directory / f".{uuid.uuid4().hex}.dll.tmp"
    try:
        shutil.copy2(binary, temporary)
        os.replace(temporary, directory / "smartevac_jupedsim.dll")
    finally:
        temporary.unlink(missing_ok=True)
    temporary_manifest = directory / f".{uuid.uuid4().hex}.json.tmp"
    try:
        temporary_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary_manifest, directory / "library.json")
    finally:
        temporary_manifest.unlink(missing_ok=True)
    print(json.dumps({"native_sha256": manifest["sha256"], "regression_required": True}))


if __name__ == "__main__":
    main()
