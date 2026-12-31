"""sfmp-std: 联邦记忆池治理算子包（纯标准库）。

收编自《SFMP 联邦记忆池仿真报告》（zr-sfmp-memory-pool）：
语义去重、冲突消解、记忆分层、联邦汇聚四类机制的可独立运行实现。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

__version__ = "0.1.0"

LAYERS = ("short", "long", "truth")
DEFAULT_LONG_LINE = 0.85
DEFAULT_PROMOTE_ACCESS = 3

# 白皮书仿真中的修饰后缀：dup 补充说明、冲突版本编号
_DUP_SUFFIX = re.compile(r"（补充说明\d+）\s*$")
_CONFLICT_SUFFIX = re.compile(r"【冲突版本\d+】\s*$")
_WS = re.compile(r"\s+")


def normalize_content(content: str) -> str:
    """剥离修饰后缀与多余空白，得到语义比对基准。"""
    text = content.strip()
    while True:
        stripped = _DUP_SUFFIX.sub("", text).strip()
        stripped = _CONFLICT_SUFFIX.sub("", stripped).strip()
        if stripped == text:
            break
        text = stripped
    return _WS.sub(" ", text)


@dataclass
class MemoryEntry:
    key: str
    content: str
    source_node: str
    confidence: float = 0.85
    layer: str = "short"
    access: int = 0
    conflict_mark: Optional[str] = None
    dup_of: Optional[str] = None
    superseded_by: Optional[str] = None

    def normalized(self) -> str:
        return normalize_content(self.content)


@dataclass
class MergeReport:
    """对应白皮书仿真报告口径：输入/去重/消解/分层/贡献度。"""

    input_count: int = 0
    dedup_merged: int = 0
    conflicts_resolved: int = 0
    escalations: int = 0
    layer_dist: Dict[str, int] = field(default_factory=lambda: {k: 0 for k in LAYERS})
    node_contribution: Dict[str, int] = field(default_factory=dict)
    conflict_chains: Dict[str, List[str]] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "input_count": self.input_count,
            "dedup_merged": self.dedup_merged,
            "conflicts_resolved": self.conflicts_resolved,
            "escalations": self.escalations,
            "layer_dist": dict(self.layer_dist),
            "node_contribution": dict(self.node_contribution),
            "conflict_chains": {k: list(v) for k, v in self.conflict_chains.items()},
        }


class MemoryPool:
    """按 key 索引的记忆池；历史条目只标记不删除（append-only 审计层）。"""

    def __init__(self, long_line: float = DEFAULT_LONG_LINE,
                 promote_access: int = DEFAULT_PROMOTE_ACCESS) -> None:
        self.long_line = long_line
        self.promote_access = promote_access
        self._entries: Dict[str, MemoryEntry] = {}
        self._audit: List[MemoryEntry] = []

    # ---------- 基础 ----------
    @property
    def entries(self) -> Dict[str, MemoryEntry]:
        return dict(self._entries)

    @property
    def audit(self) -> List[MemoryEntry]:
        return list(self._audit)

    def size(self) -> int:
        return len(self._entries)

    def get(self, key: str) -> Optional[MemoryEntry]:
        return self._entries.get(key)

    def touch(self, key: str) -> bool:
        entry = self._entries.get(key)
        if entry is None:
            return False
        entry.access += 1
        if entry.layer == "short" and entry.access >= self.promote_access:
            entry.layer = "long"
        return True

    def layer_dist(self) -> Dict[str, int]:
        dist = {k: 0 for k in LAYERS}
        for e in self._entries.values():
            dist[e.layer] += 1
        return dist

    def node_contribution(self) -> Dict[str, int]:
        contrib: Dict[str, int] = {}
        for e in self._entries.values():
            contrib[e.source_node] = contrib.get(e.source_node, 0) + 1
        return contrib

    # ---------- DEDUP-01 语义去重 ----------
    def find_semantic_dup(self, entry: MemoryEntry) -> Optional[MemoryEntry]:
        """跨 key 找语义重复的主条目（同 key 交由冲突消解处理）。"""
        norm = entry.normalized()
        for existing in self._entries.values():
            if existing.dup_of is None and existing.key != entry.key \
                    and existing.normalized() == norm:
                return existing
        return None

    def dedup_semantic(self, entry: MemoryEntry) -> MemoryEntry:
        """同内容异 key：合并为主条目＋dup 别名，原条目入审计层。"""
        main = self.find_semantic_dup(entry)
        if main is not None:
            entry.dup_of = main.key
            entry.layer = main.layer
            self._entries.pop(entry.key, None)
            self._audit.append(entry)
            return main
        self._entries[entry.key] = entry
        return entry

    # ---------- CONFLICT-01/02 冲突消解 ----------
    def resolve_conflict(self, entry: MemoryEntry,
                         node_history: Optional[Dict[str, int]] = None) -> str:
        """同 key 异值：置信度最高者为主值，其余版本留档冲突链。

        返回 "accepted" / "superseded" / "escalate"。
        """
        existing = self._entries.get(entry.key)
        if existing is None:
            self._entries[entry.key] = entry
            return "accepted"
        if existing.normalized() == entry.normalized():
            # 同 key 同内容异源：按白皮书口径视为独立冲突而非重复
            self._archive_conflict(entry, existing.key)
            return "superseded"
        if entry.confidence > existing.confidence:
            self._archive_conflict(existing, entry.key)
            self._entries[entry.key] = entry
            return "accepted"
        if entry.confidence < existing.confidence:
            self._archive_conflict(entry, existing.key)
            return "superseded"
        # 置信度并列：来源节点历史采纳数决胜，再并列保持现状（不静默换主）
        history = node_history or {}
        inc_h = history.get(entry.source_node, 0)
        cur_h = history.get(existing.source_node, 0)
        if inc_h > cur_h:
            self._archive_conflict(existing, entry.key)
            self._entries[entry.key] = entry
            return "accepted"
        self._archive_conflict(entry, existing.key)
        return "superseded"

    def _archive_conflict(self, entry: MemoryEntry, chain_key: str) -> None:
        self._audit.append(entry)
        entry.superseded_by = chain_key

    # ---------- LAYER-01 记忆分层 ----------
    def assign_layer(self, key: str, layer: Optional[str] = None) -> bool:
        entry = self._entries.get(key)
        if entry is None:
            return False
        if layer is not None:
            if layer not in LAYERS:
                raise ValueError(f"unknown layer: {layer}")
            entry.layer = layer
        elif entry.confidence >= self.long_line:
            entry.layer = "long"
        return True

    def set_truth(self, key: str) -> bool:
        """锚定级条目直接入 truth 层（如 memory.anchor）。"""
        entry = self._entries.get(key)
        if entry is None:
            return False
        entry.layer = "truth"
        return True

    # ---------- FED-01 联邦汇聚 ----------
    def federate(self, incoming: List[MemoryEntry],
                 node_history: Optional[Dict[str, int]] = None) -> MergeReport:
        """入池→去重→消解→分层→报告，一轮汇聚生命周期。"""
        report = MergeReport(input_count=len(incoming))
        for entry in incoming:
            # 先做跨 key 语义去重，同 key 异值再走冲突消解
            main = self.find_semantic_dup(entry)
            if main is not None:
                entry.dup_of = main.key
                entry.layer = main.layer
                self._audit.append(entry)
                report.dedup_merged += 1
                continue
            outcome = self.resolve_conflict(entry, node_history)
            if outcome == "accepted":
                if entry.confidence >= self.long_line and entry.layer == "short":
                    entry.layer = "long"
                report.node_contribution[entry.source_node] = (
                    report.node_contribution.get(entry.source_node, 0) + 1)
            elif outcome == "superseded":
                report.conflicts_resolved += 1
                chain = report.conflict_chains.setdefault(entry.key, [])
                chain.append(entry.source_node)
            else:
                report.escalations += 1
        report.layer_dist = self.layer_dist()
        return report


def fed02_transport(payload: dict) -> None:
    """FED-02 跨节点传输：占位，依赖真实联邦网络通道。"""
    raise NotImplementedError("FED-02 跨节点传输依赖真实联邦网络通道，未收编")


def build_demo_entries() -> list:
    """内置白皮书仿真口径的浓缩数据集（14 条汇聚前样本）。"""
    raw = [
        ("zero.cost", "零成本元规则：默认零成本，付费需审批", "hub-central-agent", 0.9),
        ("zero.cost.dup4", "零成本元规则：默认零成本，付费需审批（补充说明4）", "node-edge-sync", 0.9),
        ("efuse.count", "eFuse熔断总数768", "hub-central-agent", 0.85),
        ("efuse.count.dup3", "eFuse熔断总数768（补充说明3）", "node-dev-doubao", 0.85),
        ("truth.purity", "真值纯度评分100", "hub-central-agent", 0.9),
        ("dag.height", "Merkle主链高度1400", "hub-central-agent", 0.95),
        ("memory.anchor", "锚定Ω₀⊂⊙∞⊂Ω全域溯源", "hub-central-agent", 0.9),
        ("memory.anchor.dup5", "锚定Ω₀⊂⊙∞⊂Ω全域溯源（补充说明5）", "node-gpu-edge", 0.95),
        ("deploy.channel", "飞书审批自动部署通道", "hub-central-agent", 0.95),
        ("deploy.channel.dup6", "飞书审批自动部署通道（补充说明6）", "node-cloud-worker", 0.85),
        ("ssh.access", "SSH密钥池自动申领闭环", "hub-central-agent", 0.9),
        ("ssh.access.dup7", "SSH密钥池自动申领闭环（补充说明7）", "hub-central-agent", 0.9),
        ("sys.version", "内核V5.6-ROOTFIXED运行中", "hub-central-agent", 0.95),
        ("sys.version", "内核V5.6-ROOTFIXED运行中【冲突版本0】", "node-cloud-worker", 0.85),
    ]
    return [MemoryEntry(key=k, content=c, source_node=s, confidence=cf)
            for k, c, s, cf in raw]


def run_demo() -> tuple:
    """对内置数据集跑一轮汇聚，返回（池, 报告）。"""
    pool = MemoryPool()
    report = pool.federate(build_demo_entries())
    pool.set_truth("memory.anchor")
    report.layer_dist = pool.layer_dist()
    return pool, report


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="sfmp-std", description="联邦记忆池治理算子包")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="对内置仿真数据集跑一轮汇聚")
    sub.add_parser("status", help="池状态与层级分布")
    sub.add_parser("demo", help="内置白皮书仿真数据集演示")
    sub.add_parser("selftest", help="内置自检")
    args = parser.parse_args(argv)

    if args.cmd in ("run", "demo"):
        _, report = run_demo()
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "status":
        pool, report = run_demo()
        print(json.dumps({"size": pool.size(), "audit": len(pool.audit),
                          "layer_dist": pool.layer_dist(),
                          "node_contribution": pool.node_contribution(),
                          "report": report.as_dict()},
                         ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "selftest":
        ok = selftest()
        print("SELFTEST", "PASS" if ok else "FAIL")
        return 0 if ok else 1
    parser.print_help()
    return 0


def selftest() -> bool:
    """内置自检：核心算子行为逐项断言。"""
    # 冲突消解：高置信换主、低置信留档
    pool = MemoryPool()
    assert pool.resolve_conflict(MemoryEntry("a.b", "内容甲", "n1", 0.9)) == "accepted"
    assert pool.resolve_conflict(MemoryEntry("a.b", "内容乙", "n2", 0.95)) == "accepted"
    assert pool.get("a.b").content == "内容乙"
    assert len(pool.audit) == 1 and pool.audit[0].content == "内容甲"
    assert pool.resolve_conflict(MemoryEntry("a.b", "内容丙", "n3", 0.5)) == "superseded"
    assert pool.get("a.b").content == "内容乙"
    # 置信度并列：历史采纳数决胜
    p2 = MemoryPool()
    p2.resolve_conflict(MemoryEntry("k", "v1", "n1", 0.9))
    assert p2.resolve_conflict(MemoryEntry("k", "v2", "n2", 0.9),
                               {"n1": 5, "n2": 1}) == "superseded"
    assert p2.get("k").content == "v1"
    assert p2.resolve_conflict(MemoryEntry("k", "v3", "n3", 0.9),
                               {"n1": 1, "n3": 9}) == "accepted"
    assert p2.get("k").content == "v3"
    # 置信度并列且历史并列：保持现状不静默换主
    assert p2.resolve_conflict(MemoryEntry("k", "v4", "n4", 0.9),
                               {"n4": 9, "n3": 9}) == "superseded"
    assert p2.get("k").content == "v3"
    # 同 key 同内容异源 → 独立冲突留档（白皮书口径）
    p3 = MemoryPool()
    p3.resolve_conflict(MemoryEntry("k", "同文", "n1", 0.9))
    assert p3.resolve_conflict(MemoryEntry("k", "同文", "n2", 0.9)) == "superseded"
    assert len(p3.audit) == 1
    # 语义归一：dup 后缀与冲突版本后缀
    assert normalize_content("零成本元规则（补充说明4）") == "零成本元规则"
    assert normalize_content("锚定溯源【冲突版本5】") == "锚定溯源"
    assert normalize_content("  多  空白  ") == "多 空白"
    # 语义去重：异 key 同内容合并，主条目唯一
    p4 = MemoryPool()
    main1 = p4.dedup_semantic(MemoryEntry("m", "规则X", "n1", 0.9))
    dup = p4.dedup_semantic(MemoryEntry("m.dup1", "规则X（补充说明1）", "n2", 0.9))
    assert dup.key == main1.key and p4.size() == 1 and len(p4.audit) == 1
    assert p4.audit[0].dup_of == "m"
    # find_semantic_dup 不跨同 key
    assert p4.find_semantic_dup(MemoryEntry("m", "规则X", "n3", 0.9)) is None
    # 分层：long 按线、truth 显式、short 晋级
    p5 = MemoryPool()
    p5.resolve_conflict(MemoryEntry("hi", "高置信", "n1", 0.95))
    assert p5.get("hi").layer == "short"  # federate 才自动分层，直入池保持 short
    assert p5.assign_layer("hi") and p5.get("hi").layer == "long"
    p5.resolve_conflict(MemoryEntry("lo", "低置信", "n1", 0.5))
    assert p5.get("lo").layer == "short"
    assert p5.set_truth("lo") and p5.get("lo").layer == "truth"
    assert p5.touch("lo")  # truth 层不被 touch 晋级逻辑改动
    assert p5.get("lo").layer == "truth"
    p5.resolve_conflict(MemoryEntry("mid", "中置信", "n1", 0.7))
    for _ in range(DEFAULT_PROMOTE_ACCESS):
        p5.touch("mid")
    assert p5.get("mid").layer == "long"
    assert not p5.touch("不存在") and not p5.set_truth("不存在")
    assert p5.assign_layer("不存在") is False
    try:
        p5.assign_layer("hi", layer="bogus")
        raise AssertionError("should reject unknown layer")
    except ValueError:
        pass
    # 汇聚报告口径（内置数据集）
    pool6, report = run_demo()
    d = report.as_dict()
    assert d["input_count"] == 14
    assert d["dedup_merged"] == 5  # zero.cost.dup4/efuse.count.dup3/memory.anchor.dup5/deploy.channel.dup6/ssh.access.dup7
    assert d["conflicts_resolved"] == 1  # sys.version 异源同 key
    assert d["escalations"] == 0
    assert pool6.size() == 8
    assert sum(d["layer_dist"].values()) == pool6.size()
    assert d["layer_dist"]["truth"] == 1 and d["layer_dist"]["long"] == 7
    assert d["node_contribution"]["hub-central-agent"] == 8
    assert d["conflict_chains"]["sys.version"] == ["node-cloud-worker"]
    # 占位算子 FED-02
    try:
        fed02_transport({})
        raise AssertionError("FED-02 should be placeholder")
    except NotImplementedError:
        pass
    return True
