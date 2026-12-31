"""sfmp-std 测试集：核心算子行为与白皮书报告口径。"""

import json

import pytest

from sfmp_std import (
    DEFAULT_LONG_LINE,
    DEFAULT_PROMOTE_ACCESS,
    LAYERS,
    MemoryEntry,
    MemoryPool,
    MergeReport,
    fed02_transport,
    main,
    normalize_content,
    run_demo,
    selftest,
)


def entry(key, content, node="n1", conf=0.9):
    return MemoryEntry(key=key, content=content, source_node=node, confidence=conf)


# ---------- 归一化 ----------
def test_normalize_dup_suffix():
    assert normalize_content("零成本元规则（补充说明4）") == "零成本元规则"


def test_normalize_conflict_suffix():
    assert normalize_content("锚定溯源【冲突版本5】") == "锚定溯源"


def test_normalize_whitespace():
    assert normalize_content("  多  空白  ") == "多 空白"


def test_normalize_plain_unchanged():
    assert normalize_content("普通内容") == "普通内容"


# ---------- 冲突消解 ----------
def test_conflict_higher_confidence_wins():
    pool = MemoryPool()
    assert pool.resolve_conflict(entry("k", "甲", "n1", 0.8)) == "accepted"
    assert pool.resolve_conflict(entry("k", "乙", "n2", 0.95)) == "accepted"
    assert pool.get("k").content == "乙"


def test_conflict_lower_confidence_archived():
    pool = MemoryPool()
    pool.resolve_conflict(entry("k", "甲", "n1", 0.95))
    assert pool.resolve_conflict(entry("k", "乙", "n2", 0.5)) == "superseded"
    assert pool.get("k").content == "甲"
    assert len(pool.audit) == 1 and pool.audit[0].content == "乙"


def test_conflict_tie_break_by_history():
    pool = MemoryPool()
    pool.resolve_conflict(entry("k", "v1", "n1", 0.9))
    assert pool.resolve_conflict(entry("k", "v2", "n2", 0.9),
                                 {"n1": 2, "n2": 7}) == "accepted"
    assert pool.get("k").content == "v2"


def test_conflict_tie_keeps_incumbent():
    pool = MemoryPool()
    pool.resolve_conflict(entry("k", "v1", "n1", 0.9))
    assert pool.resolve_conflict(entry("k", "v2", "n2", 0.9),
                                 {"n1": 5, "n2": 5}) == "superseded"
    assert pool.get("k").content == "v1"


def test_conflict_same_key_same_content_is_conflict():
    pool = MemoryPool()
    pool.resolve_conflict(entry("k", "同文", "n1", 0.9))
    assert pool.resolve_conflict(entry("k", "同文", "n2", 0.9)) == "superseded"
    assert len(pool.audit) == 1


def test_conflict_chain_records_source():
    pool = MemoryPool()
    pool.resolve_conflict(entry("k", "甲", "n1", 0.95))
    pool.resolve_conflict(entry("k", "乙", "n2", 0.6))
    assert pool.audit[0].superseded_by == "k"


# ---------- 语义去重 ----------
def test_dedup_merges_dup_key():
    pool = MemoryPool()
    main1 = pool.dedup_semantic(entry("m", "规则X", "n1"))
    dup = pool.dedup_semantic(entry("m.dup1", "规则X（补充说明1）", "n2"))
    assert dup.key == main1.key
    assert pool.size() == 1 and len(pool.audit) == 1
    assert pool.audit[0].dup_of == "m"


def test_find_semantic_dup_skips_same_key():
    pool = MemoryPool()
    pool.dedup_semantic(entry("m", "规则X", "n1"))
    assert pool.find_semantic_dup(entry("m", "规则X", "n2")) is None


# ---------- 分层 ----------
def test_layer_long_by_confidence_line():
    pool = MemoryPool()
    pool.resolve_conflict(entry("hi", "高", "n1", 0.9))
    assert pool.assign_layer("hi")
    assert pool.get("hi").layer == "long"


def test_layer_short_below_line():
    pool = MemoryPool()
    pool.resolve_conflict(entry("lo", "低", "n1", 0.5))
    pool.assign_layer("lo")
    assert pool.get("lo").layer == "short"


def test_layer_truth_explicit_and_touch_safe():
    pool = MemoryPool()
    pool.resolve_conflict(entry("t", "锚", "n1", 0.9))
    assert pool.set_truth("t")
    pool.touch("t")
    assert pool.get("t").layer == "truth"


def test_touch_promotes_short_to_long():
    pool = MemoryPool()
    pool.resolve_conflict(entry("mid", "中", "n1", 0.7))
    for _ in range(DEFAULT_PROMOTE_ACCESS):
        pool.touch("mid")
    assert pool.get("mid").layer == "long"


def test_layer_rejects_unknown():
    pool = MemoryPool()
    pool.resolve_conflict(entry("k", "v", "n1"))
    with pytest.raises(ValueError):
        pool.assign_layer("k", layer="bogus")


def test_missing_key_operations_return_false():
    pool = MemoryPool()
    assert not pool.touch("nope")
    assert not pool.set_truth("nope")
    assert not pool.assign_layer("nope")


# ---------- 联邦汇聚与报告 ----------
def test_federate_demo_report_matches_whitepaper():
    pool, report = run_demo()
    d = report.as_dict()
    assert d["input_count"] == 14
    assert d["dedup_merged"] == 5
    assert d["conflicts_resolved"] == 1
    assert d["escalations"] == 0
    assert pool.size() == 8
    assert d["layer_dist"]["truth"] == 1 and d["layer_dist"]["long"] == 7
    assert d["node_contribution"]["hub-central-agent"] == 8
    assert d["conflict_chains"]["sys.version"] == ["node-cloud-worker"]


def test_federate_layer_dist_sums_to_pool_size():
    pool, report = run_demo()
    assert sum(report.layer_dist.values()) == pool.size()


def test_federate_empty_input():
    pool = MemoryPool()
    report = pool.federate([])
    assert report.input_count == 0 and pool.size() == 0


def test_merge_report_as_dict_roundtrip():
    _, report = run_demo()
    d = report.as_dict()
    assert json.loads(json.dumps(d))["input_count"] == 14


# ---------- 占位与 CLI ----------
def test_fed02_placeholder():
    with pytest.raises(NotImplementedError):
        fed02_transport({})


def test_cli_demo_outputs_report(capsys):
    assert main(["demo"]) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["input_count"] == 14


def test_cli_selftest_pass(capsys):
    assert main(["selftest"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_cli_status(capsys):
    assert main(["status"]) == 0
    assert "layer_dist" in capsys.readouterr().out


def test_builtin_selftest():
    assert selftest() is True


def test_layers_constant():
    assert LAYERS == ("short", "long", "truth")
    assert DEFAULT_LONG_LINE == 0.85
