"""Strict parsing and checksum verification for metre-based protocols 2.x."""

from .engine import input_payload, logical_digest, validate
from .models import ContinuousConfig, ContinuousResult, ContinuousScenario, SUPPORTED_MODEL_VERSIONS
from ..core.simulation import canonical_hash
from ..storage.codec import decode


def scenario_from_dict(value):
    if not isinstance(value, dict) or value.get("schema_version") not in ("2.0", "2.1"):
        raise ValueError("连续场景必须显式声明 schema_version=2.0 或 2.1")
    scenario = decode(value, ContinuousScenario)
    if scenario.schema_version == "2.0" and any(e.action != "close" for e in scenario.events):
        raise ValueError("出口重开需要场景协议 2.1")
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
    if result.schema_version not in ("2.0", "2.1", "2.2") or result.status not in ("completed", "trapped", "stalled", "timeout", "cancelled", "error"):
        raise ValueError("连续模型结果版本或终止状态无效")
    if result.input_hash != canonical_hash(input_payload(result.scenario, result.config)):
        raise ValueError("连续模型输入哈希校验失败")
    if result.logical_digest != logical_digest(result):
        raise ValueError("连续模型逻辑摘要校验失败")
    snapshot = result.final_snapshot
    if (snapshot.run_id, snapshot.step_index, snapshot.status) != (result.run_id, result.step_index, result.status):
        raise ValueError("最终快照与运行状态不一致")
    if result.schema_version == "2.2":
        if snapshot.schema_version != "2.2":
            raise ValueError("结果 2.2 需要包含出口状态的快照 2.2")
        definitions = {e.event_id: e for e in result.scenario.events}
        records = {e.event_id: e for e in result.event_log}
        if len(records) != len(result.event_log) or records.keys() != definitions.keys():
            raise ValueError("事件日志须完整且每个事件仅有一条记录")
        for event_id, record in records.items():
            definition = definitions[event_id]
            if ((record.exit_id, record.action, record.requested_time_s)
                    != (definition.exit_id, definition.action, definition.requested_time_s)):
                raise ValueError("事件日志与事件定义不一致")
            if record.status not in ("applied", "noop", "pending", "failed", "superseded"):
                raise ValueError("未知事件状态")
            if record.status in ("applied", "noop"):
                if record.actual_time_s is None or not (
                        record.requested_time_s - 1e-9 <= record.actual_time_s <= snapshot.time_s + 1e-9):
                    raise ValueError("事件生效时间无效")
            elif record.actual_time_s is not None:
                raise ValueError("未生效事件不能记录生效时间")
            if record.status == "superseded":
                successor = definitions.get(record.superseded_by)
                if (successor is None or successor.exit_id != record.exit_id
                        or (successor.requested_time_s, successor.event_id) <= (record.requested_time_s, event_id)
                        or successor.requested_time_s > snapshot.time_s + 1e-9):
                    raise ValueError("撤销事件缺少已请求的后继事件")
            elif record.superseded_by is not None:
                raise ValueError("仅被替代的事件可以设置 superseded_by")
        open_ids = {e.exit_id for e in result.scenario.exits}
        for record in sorted((r for r in records.values() if r.status in ("applied", "noop")),
                             key=lambda r: (r.actual_time_s, r.requested_time_s, r.event_id)):
            wanted = record.action == "open"
            if (record.exit_id in open_ids) == wanted:
                if record.status != "noop":
                    raise ValueError("重复事件必须记录为 noop")
            elif record.status != "applied":
                raise ValueError("出口状态改变必须记录为 applied")
            if wanted:
                open_ids.add(record.exit_id)
            else:
                open_ids.discard(record.exit_id)
        if tuple(sorted(open_ids)) != snapshot.open_exit_ids:
            raise ValueError("最终出口状态与事件日志不一致")
    metrics = result.metrics
    if metrics.initial_count != len(result.scenario.agents) or metrics.remaining_count != len(snapshot.active_positions):
        raise ValueError("连续模型人数与快照不一致")
    if metrics.evacuated_count + metrics.remaining_count != metrics.initial_count:
        raise ValueError("连续模型人数不守恒")
    return result
