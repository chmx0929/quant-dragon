# -*- coding: utf-8 -*-
"""板块（申万行业）对照层 —— 国金板块代码 ↔ 名称 ↔ 同花顺行业代码（2026-11-12 新增）。

## 为什么需要这一层

项目原有的「题材 → 指数」体系是**单源**的：题材名必须命中同花顺概念指数
（88x/86x 段），由 `quant.news.theme_map.THS_VERIFIED` 钉死，再用
`quant.ths_concept.resolve.resolve_pinned` 逐次校验、fail-closed。它解决了
「同一个题材名在不同位置落到不同指数」的问题，但留下三个结构性缺口：

1. **没有层级**。同花顺 1604 个概念之间没有一级/二级父子关系，因此回答不了
   「这条消息落在哪个大行业上」——`engine/theme_pick.py` 只能按单个题材
   各算各的，题材与行业的口径互不相通。
2. **概念成分无历史**。`ths_member` 只有当前快照、无 `in/out_date`，
   前视偏差无法修（README「前视偏差」条目为"无法修"）。
3. **热度只有一个源**。题材进池的门槛是 `MIN_LIMIT_UP`（涨停家数），
   没有第二个独立口径可以交叉，判错也无从发现。

国金证券的板块口径是**申万一级(HZ) / 申万二级(HY) 行业 + 概念(GN)**，
并随技能包分发了一张静态白名单：`gjCode ↔ 板块名 ↔ 同花顺行业代码(S1101…)`。
这是一张**现成的跨源对照表** —— 既能把"题材"挂到"行业"上，也能反查同花顺代码，
正好补上第 1、3 个缺口的口径基础（第 2 个缺口它不解决，见下）。

## ★ 覆盖边界（必须写在代码里，否则会被当成万能映射）

- 本表 **162 条全部是申万行业**：一级 31 条(`HZ`) + 二级 131 条(`HY`)，
  **概念板块(`GN`) 0 条**。
- 项目现有题材绝大多数是**概念**（低空经济 / 固态电池 / CPO / 数据要素…），
  在申万行业里没有同名项 ⇒ 本模块对它们只能 `ok=False`（fail-closed），
  **不做语义近似、不做模糊扩写**。理由与「医药→医药电商」「芯片→存储芯片」
  是同一条：模糊匹配的错误是静默的，而题材错配会一路传到选股结果。
- 因此本模块的定位是「**行业侧对照 + 交叉校验**」，
  **不是** `theme_map` / `resolve_pinned` 的替代品，也不改任何选股口径。

## 本模块**不**做的事

- 不判断哪个板块值得买，不出行业配置或轮动结论（合规边界，不在代码里实现）。
- 不补第 2 个缺口：国金板块清单是**静态清单快照**，不是成分股历史快照，
  拿不到 `in/out_date` 就仍然没有 PIT 成分。
- 不联网、不调 MCP：只读 `data/sector/block_whitelist_<vintage>.json`。
  真实取数走 `datahub/adapters/guojin_adapter.py` + `scripts/fetch_guojin_sector.py`。

## 快照纪律

`data/sector/block_whitelist_20261016.json` 配 `block_whitelist_20261016.vintage`
（sidecar 内记 `sha1/bytes/source/fetched_at/count`）。更新只能**整份替换 + 文件名带
新 vintage**，不允许原地改条目——否则历史报告里的板块名就无法回溯到当时的清单。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SECTOR_DIR = ROOT / "data" / "sector"

#: 当前默认快照（vintage 写进文件名，改动即换名）
DEFAULT_SNAPSHOT = SECTOR_DIR / "block_whitelist_20261016.json"
DEFAULT_VINTAGE = SECTOR_DIR / "block_whitelist_20261016.vintage"

#: gjCode 前缀 → 板块级别。国金申万口径：HZ 一级、HY 二级、GN 概念。
LEVEL_BY_PREFIX = {"HZ": "一级", "HY": "二级", "GN": "概念"}

#: 申万二级行业名常用的罗马数字后缀（"证券Ⅱ"/"林业Ⅱ"/"动物保健Ⅱ"）。
#: 它只是与母公司行业区分的写法，不带语义；项目题材名一律不带。
_ROMAN_SUFFIX = ("Ⅰ", "Ⅱ", "Ⅲ", "Ⅳ", "Ⅴ")


@dataclass(frozen=True)
class Block:
    """一个国金板块的静态信息（只含清单字段，不含行情）。"""

    gj_code: str        # 国金板块代码，如 HY0024.BK
    name: str           # 板块名，如「半导体」
    ths_code: str       # 同花顺行业代码，如 S27 / S1101（概念板块为空）
    level: str          # 一级 / 二级 / 概念

    @property
    def prefix(self) -> str:
        """gjCode 前缀（HZ/HY/GN），用于按级别过滤。"""
        return self.gj_code.split(".")[0][:2]

    def to_dict(self) -> dict:
        """转 dict（报告/落盘用）。"""
        return {"gj_code": self.gj_code, "name": self.name,
                "ths_code": self.ths_code, "level": self.level}


@dataclass
class BlockHit:
    """`resolve_block` 的结果 —— 命中与否都要能说清**为什么**。

    ★ 与 `ResolveResult`（同花顺指数解析）保持同样的取舍：不给"差不多"的结果。
      `candidates` 只在**名称前缀/后缀关系**明确时给出（如查「证券」命中
      「证券Ⅱ」），跨语义的近似一律不列，避免把猜测伪装成候选。
    """

    keyword: str
    ok: bool = False
    reason: str = ""
    block: Block | None = None
    match_type: str = ""                 # exact / exact_after_suffix
    candidates: list[dict] = field(default_factory=list)
    snapshot_vintage: str = ""

    def to_dict(self) -> dict:
        """转 dict；`candidates` 深拷贝，避免与缓存共享引用。"""
        d = self.__dict__.copy()
        d["block"] = self.block.to_dict() if self.block else None
        d["candidates"] = [dict(c) for c in self.candidates]
        return d

    def one_line(self) -> str:
        """一行摘要（日志/推送用）：失败给原因，成功给代码 + 匹配方式。"""
        if not self.ok or self.block is None:
            return f"{self.keyword}: ✗ {self.reason}"
        return (f"{self.keyword}: ✓ {self.block.gj_code} {self.block.name}"
                f"（{self.block.level}，THS {self.block.ths_code or '—'}，"
                f"{self.match_type}）")


_CACHE: dict[str, list[Block]] = {}


def _norm(name: str) -> str:
    """板块名归一：去首尾空白与罗马数字后缀。

    ★ 只做这两件事。**不做**去括号、去"行业/概念"后缀、同义词替换——
      那些都会让「XX概念」和「XX」被当成同一个板块，属于静默错配。
    """
    s = str(name or "").strip().replace("　", "")
    for suf in _ROMAN_SUFFIX:
        if s.endswith(suf):
            s = s[: -len(suf)]
            break
    return s.strip()


def load_blocks(path: Path | str | None = None, *, force: bool = False) -> list[Block]:
    """读快照并返回板块列表（进程内缓存；`force=True` 重读）。

    快照缺失时返回空列表而**不抛异常**——调用方据此走 fail-closed，
    与「板块清单为空」在返回值上同形，需结合 `snapshot_meta()` 区分。
    """
    p = Path(path) if path else DEFAULT_SNAPSHOT
    key = str(p)
    if not force and key in _CACHE:
        return _CACHE[key]
    if not p.exists():
        _CACHE[key] = []
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    out: list[Block] = []
    for it in raw.get("items") or []:
        code = str(it.get("gjCode") or "").strip()
        if not code:
            continue
        out.append(Block(
            gj_code=code,
            name=str(it.get("name") or "").strip(),
            ths_code=str(it.get("thsCode") or "").strip(),
            level=LEVEL_BY_PREFIX.get(code.split(".")[0][:2], "未知"),
        ))
    out.sort(key=lambda b: (b.level, b.gj_code))   # 确定性排序（纪律 7）
    _CACHE[key] = out
    return out


def clear_cache() -> None:
    """清空快照缓存（换 vintage / 测试注入时必须调）。"""
    _CACHE.clear()


def snapshot_meta(path: Path | str | None = None) -> dict:
    """返回快照的 `.vintage` 口径凭证（不存在则返回空 dict，不猜）。"""
    vp = Path(path) if path else DEFAULT_VINTAGE
    if not vp.exists():
        return {}
    try:
        return json.loads(vp.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def by_code(gj_code: str, blocks: list[Block] | None = None) -> Block | None:
    """按国金板块代码精确查（不模糊、不猜段位）。"""
    c = str(gj_code or "").strip().upper()
    for b in (blocks if blocks is not None else load_blocks()):
        if b.gj_code.upper() == c:
            return b
    return None


def to_ths(gj_code: str) -> str:
    """国金板块代码 → 同花顺行业代码（未知代码返回空串）。"""
    b = by_code(gj_code)
    return b.ths_code if b else ""


def from_ths(ths_code: str) -> list[Block]:
    """同花顺行业代码 → 国金板块（一对多，返回确定性排序的列表）。"""
    c = str(ths_code or "").strip().upper()
    if not c:
        return []
    return [b for b in load_blocks() if b.ths_code.upper() == c]


def resolve_block(name: str, *, level: str | None = None,
                  blocks: list[Block] | None = None) -> BlockHit:
    """板块名 → 唯一国金板块（fail-closed）。

    匹配只分两档，都在 `match_type` 里显式标出：

    - `exact`              —— 归一后完全相等（含"证券Ⅱ"查"证券Ⅱ"）
    - `exact_after_suffix` —— 唯一差异是罗马数字后缀（"证券" ↔ "证券Ⅱ"）

    命中多个（如"银行"在一级与二级同时存在）时不擅自挑，改为列出 `candidates`
    并给 `reason`，由调用方决定 —— 这正是本项目在"题材→指数"上踩过的坑：
    自动挑一个 = 把歧义变成静默错误。
    """
    kw = _norm(name)
    hit = BlockHit(keyword=str(name or "").strip(),
                   snapshot_vintage=str(snapshot_meta().get("snapshot_vintage") or ""))
    if not kw:
        hit.reason = "板块名为空"
        return hit

    pool = blocks if blocks is not None else load_blocks()
    if not pool:
        hit.reason = "板块快照缺失或为空（data/sector/block_whitelist_*.json）"
        return hit
    if level:
        pool = [b for b in pool if b.level == level]
        if not pool:
            hit.reason = f"级别「{level}」下无任何板块"
            return hit

    raw = str(name or "").strip().replace("　", "")
    # 档一：原样同名（连罗马数字后缀也一致）
    exact = [b for b in pool if b.name == raw]
    if len(exact) == 1:
        hit.ok, hit.block, hit.match_type = True, exact[0], "exact"
        hit.reason = "ok"
        return hit
    if len(exact) > 1:
        hit.candidates = [b.to_dict() for b in exact]
        hit.reason = (f"「{kw}」在 {len(exact)} 个级别上同名"
                      f"（{', '.join(b.gj_code for b in exact)}），需指定 level")
        return hit

    # 档二：唯一差异是罗马数字后缀（"白酒" ↔ "白酒Ⅱ"），仍要求唯一
    suffixed = [b for b in pool if _norm(b.name) == kw]
    if len(suffixed) == 1:
        hit.ok, hit.block = True, suffixed[0]
        hit.match_type = "exact_after_suffix"
        hit.reason = "ok（仅罗马数字后缀不同）"
        return hit
    if len(suffixed) > 1:
        hit.candidates = [b.to_dict() for b in suffixed]
        hit.reason = (f"「{kw}」归一后命中 {len(suffixed)} 个板块"
                      f"（{', '.join(b.gj_code for b in suffixed)}），需指定 level")
        return hit

    hit.reason = f"申万行业清单中无「{kw}」（{len(pool)} 条候选，未做语义近似）"
    return hit


def cross_check_themes(names: list[str] | None = None) -> dict:
    """把项目现有题材名与国金申万行业板块做**名称级**交叉对照。

    用途：回答"国金板块分析能覆盖项目题材池的多少"。结论是**覆盖率**，
    不是"哪些题材值得看"。默认取 `theme_map.THS_VERIFIED` 的全部题材名
    （即线上会被钉定解析的那批），逐条给 `ok/reason`。

    返回
    ----
    ``{"total", "matched", "unmatched", "coverage_pct",
       "by_match_type", "items", "snapshot_vintage"}``

    ★ `coverage_pct` 是**实际计算**结果，不是估计值；分母是传入题材数。
    """
    if names is None:
        from quant.news.theme_map import theme_names as _tn  # noqa: PLC0415
        names = _tn()
    items: list[dict] = []
    matched = 0
    by_type: dict[str, int] = {}
    for n in names:
        h = resolve_block(n)
        rec = {"theme": n, "ok": h.ok, "reason": h.reason,
               "match_type": h.match_type}
        if h.ok and h.block:
            matched += 1
            rec.update({"gj_code": h.block.gj_code, "block": h.block.name,
                        "level": h.block.level, "ths_code": h.block.ths_code})
            by_type[h.match_type] = by_type.get(h.match_type, 0) + 1
        elif h.candidates:
            rec["candidates"] = [c["gj_code"] for c in h.candidates]
        items.append(rec)
    total = len(names)
    return {
        "total": total,
        "matched": matched,
        "unmatched": total - matched,
        "coverage_pct": round(matched / total * 100, 2) if total else 0.0,
        "by_match_type": dict(sorted(by_type.items())),
        "items": items,
        "snapshot_vintage": str(snapshot_meta().get("snapshot_vintage") or ""),
    }


def block_coverage() -> dict:
    """快照自身的结构统计（级别分布 + 同花顺代码覆盖率），用于体检与文档。"""
    blocks = load_blocks()
    by_level: dict[str, int] = {}
    with_ths = 0
    for b in blocks:
        by_level[b.level] = by_level.get(b.level, 0) + 1
        if b.ths_code:
            with_ths += 1
    meta = snapshot_meta()
    return {
        "count": len(blocks),
        "by_level": dict(sorted(by_level.items())),
        "with_ths_code": with_ths,
        "without_ths_code": len(blocks) - with_ths,
        "snapshot_vintage": meta.get("snapshot_vintage", ""),
        "snapshot_sha1": meta.get("sha1", ""),
        "source": meta.get("source", ""),
    }


def main() -> int:
    """CLI：`python -m quant.sector.guojin_blocks [--name 半导体] [--coverage]`。

    只做**查询与统计**，不产出任何板块评价或投资结论。
    """
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse

    ap = argparse.ArgumentParser(description="国金板块对照层（只读）")
    ap.add_argument("--name", help="按板块名查询（如 半导体 / 证券）")
    ap.add_argument("--coverage", action="store_true", help="打印快照结构统计")
    ap.add_argument("--cross", action="store_true",
                    help="与 theme_map.THS_VERIFIED 做名称级交叉对照")
    a = ap.parse_args()

    if a.coverage:
        print(json.dumps(block_coverage(), ensure_ascii=False, indent=2))
    if a.cross:
        print(json.dumps(cross_check_themes(), ensure_ascii=False, indent=2))
    if a.name:
        h = resolve_block(a.name)
        print(json.dumps(h.to_dict(), ensure_ascii=False, indent=2))
    if not (a.coverage or a.cross or a.name):
        print(json.dumps(block_coverage(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
