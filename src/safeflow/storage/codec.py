"""Strict, side-effect-free JSON conversion for member B's file services."""

import json
import math
import re
import types
from dataclasses import fields, is_dataclass
from typing import Union, get_args, get_origin, get_type_hints

from .models import (
    Scenario, SimulationConfig, RunResult, ValidationError,
    ValidationIssue, ValidationReport, TERMINAL_STATUSES, to_dict,
)


def _fail(path, message):
    raise ValidationError(ValidationReport((ValidationIssue(path, "type", message),)))


def decode(value, expected, path="$"):
    """Validate the entire shape, rejecting unknown keys and bool-as-number."""
    origin = get_origin(expected)
    args = get_args(expected)
    if origin in (Union, types.UnionType):
        if value is None and type(None) in args:
            return None
        target = next(item for item in args if item is not type(None))
        return decode(value, target, path)
    if is_dataclass(expected):
        if not isinstance(value, dict):
            _fail(path, "应为对象")
        hints = get_type_hints(expected)
        unknown = value.keys() - hints.keys()
        if unknown:
            _fail(path, f"未知字段 {sorted(unknown)}")
        kwargs = {key: decode(item, hints[key], f"{path}.{key}") for key, item in value.items()}
        try:
            return expected(**kwargs)
        except TypeError:
            _fail(path, f"缺少 {expected.__name__} 必填字段")
    if origin is tuple:
        if not isinstance(value, (list, tuple)):
            _fail(path, "应为数组")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(decode(item, args[0], f"{path}[{i}]") for i, item in enumerate(value))
        if len(value) != len(args):
            _fail(path, f"数组长度应为 {len(args)}")
        return tuple(decode(item, kind, f"{path}[{i}]") for i, (item, kind) in enumerate(zip(value, args)))
    if expected is float:
        if type(value) not in (int, float):
            _fail(path, "应为有限数值")
        try:
            converted = float(value)
        except OverflowError:
            _fail(path, "数值超出浮点范围")
        if not math.isfinite(converted):
            _fail(path, "应为有限数值")
        return converted
    if type(value) is not expected:
        _fail(path, f"应为 {expected.__name__}")
    return value


def _require_fields(value, required):
    if not isinstance(value, dict):
        _fail("$", "应为对象")
    missing = set(required) - value.keys()
    if missing:
        _fail("$", f"缺少必填字段 {sorted(missing)}")


def scenario_from_dict(value) -> Scenario:
    _require_fields(value, (
        "schema_version", "scenario_id", "name", "width", "height", "cell_size_m",
        "grid", "exits", "agents", "events",
    ))
    scenario = decode(value, Scenario)
    if scenario.schema_version != "1.0":
        _fail("$.schema_version", "仅支持场景版本 1.0")
    return scenario


def config_from_dict(value) -> SimulationConfig:
    _require_fields(value, (
        "dt_s", "max_steps", "movement_rule_version", "strategy", "strategy_params",
        "motion_seed", "metrics_config", "stall_config",
    ))
    return decode(value, SimulationConfig)


def result_from_dict(value) -> RunResult:
    result = decode(value, RunResult)
    if result.schema_version != "1.0":
        _fail("$.schema_version", "仅支持结果版本 1.0")
    if result.status not in TERMINAL_STATUSES:
        _fail("$.status", "结果必须处于明确终态")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", result.run_id):
        _fail("$.run_id", "运行 ID 仅支持 1—64 位字母、数字、连字符和下划线")
    snapshot = result.final_snapshot
    if (snapshot.run_id, snapshot.step_index, snapshot.status) != (result.run_id, result.step_index, result.status):
        _fail("$.final_snapshot", "最终快照与运行标识、步号或状态不一致")
    if result.metrics.initial_count != len(result.scenario.agents):
        _fail("$.metrics.initial_count", "初始人数与场景不一致")
    if result.metrics.remaining_count != len(snapshot.active_positions):
        _fail("$.metrics.remaining_count", "剩余人数与最终位置不一致")
    if result.metrics.evacuated_count + result.metrics.remaining_count != result.metrics.initial_count:
        _fail("$.metrics", "人数不守恒")
    from ..core.simulation import canonical_hash, logical_digest_for_result
    if result.input_hash != canonical_hash({"scenario": result.scenario, "config": result.config}):
        _fail("$.input_hash", "输入副本哈希校验失败")
    if result.logical_digest != logical_digest_for_result(result):
        _fail("$.logical_digest", "逻辑结果摘要校验失败")
    return result


def dumps(value) -> str:
    return json.dumps(to_dict(value), ensure_ascii=False, allow_nan=False, indent=2)


def loads(text: str):
    def reject_constant(value):
        _fail("$", f"JSON 不允许 {value}")

    def reject_duplicates(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                _fail("$", f"重复字段 {key}")
            result[key] = value
        return result

    try:
        return json.loads(text, parse_constant=reject_constant, object_pairs_hook=reject_duplicates)
    except json.JSONDecodeError as error:
        _fail("$", f"JSON 格式错误，行 {error.lineno}，列 {error.colno}")
