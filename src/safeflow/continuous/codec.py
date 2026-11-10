"""Strict parsing and checksum verification for metre-based protocols 2.x."""

from .engine import input_payload, logical_digest, validate
from .models import ContinuousConfig, ContinuousResult, ContinuousScenario, SUPPORTED_MODEL_VERSIONS
from ..core.simulation import canonical_hash
from ..storage.codec import decode


def scenario_from_dict(value):
    if not isinstance(value, dict) or value.get("schema_version") != "2.0":
        raise ValueError("连续场景必须显式声明 schema_version=2.0")
    scenario = decode(value, ContinuousScenario)
    if scenario.schema_version != "2.0":
        raise ValueError("连续模型场景仅支持协议 2.0")
    return scenario


def config_from_dict(value):
    return decode(value, ContinuousConfig)


def result_from_dict(value):
    result = decode(value, ContinuousResult)
    if result.config.movement_rule_version not in SUPPORTED_MODEL_VERSIONS:
        raise ValueError("未知连续模型版本")
    if result.config.movement_rule_version == "continuous-v1" and result.metrics.navigation_yields != 0:
        raise ValueError("continuous-v1 不包含导航退让计数")
    validate(result.scenario, result.config, historical=True)
    if result.schema_version not in ("2.0", "2.1") or result.status not in ("completed", "trapped", "stalled", "timeout", "cancelled", "error"):
        raise ValueError("连续模型结果版本或终止状态无效")
    if result.input_hash != canonical_hash(input_payload(result.scenario, result.config)):
        raise ValueError("连续模型输入哈希校验失败")
    if result.logical_digest != logical_digest(result):
        raise ValueError("连续模型逻辑摘要校验失败")
    snapshot = result.final_snapshot
    if (snapshot.run_id, snapshot.step_index, snapshot.status) != (result.run_id, result.step_index, result.status):
        raise ValueError("最终快照与运行状态不一致")
    metrics = result.metrics
    if metrics.initial_count != len(result.scenario.agents) or metrics.remaining_count != len(snapshot.active_positions):
        raise ValueError("连续模型人数与快照不一致")
    if metrics.evacuated_count + metrics.remaining_count != metrics.initial_count:
        raise ValueError("连续模型人数不守恒")
    return result
