"""Check application-local native dependency validation."""

import hashlib
import importlib.util
from pathlib import Path

import pytest


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts/verify_package.py"
SPEC = importlib.util.spec_from_file_location("verify_delivery_test", MODULE_PATH)
DELIVERY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DELIVERY)


def runtime_fixture(tmp_path):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    library = runtime / "MSVCP140.dll"
    library.write_bytes(b"test-runtime")
    digest = hashlib.sha256(library.read_bytes()).hexdigest()
    (tmp_path / "runtime-assets.json").write_text(
        DELIVERY.dumps({"app_local": [{"filename": library.name, "sha256": digest}]}), encoding="utf-8")
    return runtime / "python.exe", library


def test_delivery_uses_verified_application_local_runtime(tmp_path):
    executable, library = runtime_fixture(tmp_path)
    result = DELIVERY.verify_local_runtime(tmp_path, executable, [str(library)])
    assert result[0]["loaded_from"] == str(library.resolve())


def test_delivery_rejects_host_runtime_resolution(tmp_path):
    executable, library = runtime_fixture(tmp_path)
    with pytest.raises(RuntimeError, match="未从交付目录加载"):
        DELIVERY.verify_local_runtime(tmp_path, executable, [str(tmp_path / "system" / library.name)])


def test_delivery_rejects_modified_runtime_bytes(tmp_path):
    executable, library = runtime_fixture(tmp_path)
    library.write_bytes(b"modified")
    with pytest.raises(RuntimeError, match="摘要不一致"):
        DELIVERY.verify_local_runtime(tmp_path, executable, [str(library)])
