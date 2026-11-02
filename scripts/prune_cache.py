#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回测缓存体检 / 清理 —— `data/backtest/cache/` 的体积治理入口。

为什么需要
----------
2026-10-01 第三轮工程审计实测：该目录 **1.3GB**，其中
`marketx_{start}_{end}.pkl` 单文件 **395MB**（A 股全市场 × 543 交易日 × 9 字段）。
只要回测窗口的 `days[0]/days[-1]` 挪一天，就会**多存一份等大的副本**：

    marketx_20240102_20260929.pkl   395MB
    marketx_20240102_20260930.pkl   395MB    ← 只差一天
    marketx_20251009_20260930.pkl   145MB
    market_{20240102}_{20260929}.pkl 206MB

这些全部是可重建的派生物（`.gitignore` 已声明），删掉后重跑回测即可恢复。

用法
----
  # ① 只看体检与清理计划（**默认不删任何东西**）
  E:/anaconda3/python.exe scripts/prune_cache.py

  # ② 每个窗口族只保留最近 1 份，真正执行删除
  E:/anaconda3/python.exe scripts/prune_cache.py --keep 1 --yes

  # ③ 只清理 marketx 族，保留最近 2 份
  E:/anaconda3/python.exe scripts/prune_cache.py --keep 2 --groups marketx_ --yes

★ 安全约定：默认 dry-run；`--keep 0` 会清空该族全部窗口缓存（需 `--yes`）。
★ `plan_*` / `portfolio_themes_*` 不参与默认清理 —— 它们按**参数**键控、
  单份仅几 MB 且会被几何扫参复用，误删会让扫参白跑一遍。

`--artifacts`（2026-10-06，P2-G；2026-11-02 收口）：改治 **`artifacts/`**
------------------------------------------------------------------
该目录已被 `.gitignore` 忽略（不会入库），但会**只增不减**地堆积测试日志与
一次性探针脚本（2026-10-06 实测 35 个文件）。本模式给出**可审计的清理规则**：

- **候选**：`*.log`（测试日志）+ `_*.py`（一次性探针脚本，**须显式 `--include-py`**）。
- **永不删**（按模式保护）：`*.before-*`、`*.bak*`、`*.pre-*` —— 这些是
  「改动前的那一版」，可能被报告引用（纪律 26）。
- **永不删**（按引用保护）：文件名出现在项目**代码 / 文档 / 报告**里的，一律保留。
- ★ **永不进入的目录**：`artifacts/panorama/` —— 它是**线上取数区**，
  `panorama_fetch/analyze/report.py` 与其下的 `context.json`、`_market.json`、
  `analysis.json` 是 09:00 流水线的**输入**，不是临时物。
- ★ **永不删的名字**：`_ARTIFACT_KEEP_NAMES` 里已交付报告/持久化数据的**生成器**。
- 同样**默认 dry-run**，必须显式 `--yes` 才真删。

★ 2026-11-02 教训（为什么加 `--include-py` 与 KEEP 名单）
------------------------------------------------------
`artifacts/` 是「本地取证区」而非「派生物堆」，同一目录里混着三类东西：
① 一次性探针（可删）② 线上管线的取数脚本与输入（删了 09:00 直接坏）
③ 已交付报告/研究结论的**唯一生成器**（删了数字再也复现不出来）。
按「`_` 前缀 / 未被引用」一刀切会同时命中 ②③：`_market.json` 恰好以下划线开头，
而取证脚本的引用只写在**注释**里、脚本之间还是**链式**引用（A 引用 B，B 无引用），
单轮 `_referenced_names()` 判不出来。故：`.py` 默认不动，要动必须显式声明。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest import cache as BC  # noqa: E402


def _mb(n: int) -> str:
    return f"{n / 1048576:.1f} MB"


#: `--artifacts` 模式**永不删**的模式（改动前的那一版，可能被报告引用 —— 纪律 26）。
_ARTIFACT_PROTECT = ("before-", ".bak", ".pre-")

#: `--artifacts` 模式**永不进入**的子目录：线上取数区（09:00 流水线的输入）。
_ARTIFACT_SKIP_DIRS = ("panorama",)

#: `--artifacts` 模式**永不删**的文件名：已交付报告 / 持久化数据的生成器。
#: 删掉它们不会让线上报错，但会让 `reports/*.html`、`data/etf|fund|margin/*.pkl`
#: 再也复现不出来 —— 属「静默丢可复现性」，比报错更糟。
_ARTIFACT_KEEP_NAMES = frozenset({
    "panorama_fetch.py", "panorama_analyze.py", "panorama_report.py", "panorama_brief.py",
    "make_1min_report.py", "make_30min_report.py", "make_ledger_report.py",
    "make_live_verify_report.py",
    "fetch_etf.py", "fetch_fundamentals.py", "fetch_margin.py",
    "build_fund_snap.py", "build_intraday_features.py", "backfill_limit_detail.py",
})

#: `--artifacts` 模式的候选后缀 / 命名。
_ARTIFACT_CANDIDATE_SUFFIX = (".log",)
_ARTIFACT_CANDIDATE_PREFIX = ("_",)      # `_gate_test.py` / `_fp_bak.json` 类一次性产物


def _referenced_names() -> set[str]:
    """收集项目**代码 / 文档 / 报告**里出现过的文件名（纪律 26：删前必查引用）。

    只扫「可能引用产物」的目录，跳过 `data/`（2400 个文件、体量大且不回引）。
    """
    import re as _re
    names: set[str] = set()
    dirs = [ROOT, ROOT / "scripts", ROOT / "quant", ROOT / "engine",
            ROOT / "datahub", ROOT / "config", ROOT / "reports"]
    suf = (".py", ".md", ".html", ".json", ".txt", ".toml")
    for d in dirs:
        if not d.is_dir():
            continue
        for p in d.glob("*"):
            if not p.is_file() or p.suffix.lower() not in suf:
                continue
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            names.update(_re.findall(r"[\w\-.]+\.(?:log|py|json|jsonl|html|md|txt)", txt))
    return names


def _prune_artifacts(older_than_days: int, yes: bool, include_py: bool = False) -> int:
    """治理 `artifacts/`：dry-run 打印计划；`yes=True` 才真删。返回退出码。

    ★ `include_py=False`（默认）时**不动任何 `.py`** —— 该目录里混着线上取数脚本与
    已交付报告的生成器，按命名启发式删 `.py` 会静默丢可复现性（2026-11-02 实测踩过）。
    """
    import time
    art = ROOT / "artifacts"
    if not art.is_dir():
        print(f"[artifacts] 目录不存在：{art}", file=sys.stderr)
        return 0

    refs = _referenced_names()
    now = time.time()
    cands: list[tuple[Path, int]] = []
    total_bytes = 0
    skipped_live = 0
    for p in sorted(art.rglob("*")):
        if not p.is_file():
            continue
        total_bytes += p.stat().st_size
        name = p.name
        rel_parts = p.relative_to(art).parts
        if rel_parts and rel_parts[0] in _ARTIFACT_SKIP_DIRS:
            skipped_live += 1
            continue
        if name in _ARTIFACT_KEEP_NAMES:
            continue
        if any(k in name for k in _ARTIFACT_PROTECT):
            continue
        hit_suffix = name.endswith(_ARTIFACT_CANDIDATE_SUFFIX)
        hit_prefix = name.startswith(_ARTIFACT_CANDIDATE_PREFIX)
        if not (hit_suffix or hit_prefix):
            continue
        if name.endswith(".py") and not include_py:
            continue
        if name in refs:
            continue
        age_days = (now - p.stat().st_mtime) / 86400.0
        if older_than_days > 0 and age_days < older_than_days:
            continue
        cands.append((p, p.stat().st_size))

    print(f"[artifacts] 目录 {art}")
    print(f"[artifacts] 合计 {_mb(total_bytes)} / {len(list(art.rglob('*')))} 个条目")
    print(f"[artifacts] 线上取数区已跳过 {skipped_live} 个（{','.join(_ARTIFACT_SKIP_DIRS)}/）")
    print(f"[artifacts] 被代码 / 文档 / 报告引用的名字 {len(refs)} 个（这些一律保留）")
    print(f"[artifacts] 清理计划（候选后缀 {_ARTIFACT_CANDIDATE_SUFFIX} / "
          f"前缀 {_ARTIFACT_CANDIDATE_PREFIX}；"
          f"保护 {_ARTIFACT_PROTECT}；"
          f"{'含 .py' if include_py else '不含 .py（需 --include-py）'}；"
          f"{'不限 mtime' if older_than_days <= 0 else f'仅 mtime > {older_than_days} 天'}）：")
    freed = 0
    for p, sz in cands:
        freed += sz
        print(f"    待删  {p.relative_to(ROOT).as_posix()}  ({_mb(sz)})")
    if not cands:
        print("    （无候选 —— 已是最干净状态）")
    print(f"[artifacts] 预计释放 {_mb(freed)}")

    if not yes:
        print("\n[artifacts] 这是 dry-run，未删除任何文件。"
              "确认无误后加 `--yes` 执行。")
        return 0

    n = 0
    for p, _ in cands:
        try:
            p.unlink()
            n += 1
        except OSError as e:
            print(f"    ✗ 删除失败 {p.name}: {e}", file=sys.stderr)
    print(f"\n[artifacts] 已删除 {n} 个文件，释放 {_mb(freed)}")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="回测缓存体检 / 清理（默认 dry-run）")
    ap.add_argument("--keep", type=int, default=1,
                    help="每个窗口族保留最近 N 份（按文件名里的日期；默认 1）")
    ap.add_argument("--groups", default=None,
                    help="逗号分隔的族前缀，默认 marketx_,market_,limits_")
    ap.add_argument("--yes", action="store_true",
                    help="真正执行删除（不加则只打印计划）")
    ap.add_argument("--artifacts", action="store_true",
                    help="改为治理 artifacts/（测试日志 + 一次性探针；同样默认 dry-run）")
    ap.add_argument("--include-py", action="store_true",
                    help="--artifacts 模式下连 .py 一起治（默认不动 .py：该目录含线上取数与报告生成器）")
    ap.add_argument("--older-than", type=int, default=0,
                    help="--artifacts 模式下只处理 mtime 早于 N 天的文件（0 = 不限）")
    args = ap.parse_args()

    if args.artifacts:
        return _prune_artifacts(args.older_than, args.yes, include_py=args.include_py)

    prefixes = (tuple(x.strip() for x in args.groups.split(",") if x.strip())
                if args.groups else BC.WINDOW_KEYED_PREFIXES)

    rep = BC.cache_report()
    if not rep["exists"]:
        print(f"[cache] 目录不存在：{rep['dir']}", file=sys.stderr)
        return 0

    print(f"[cache] 目录 {rep['dir']}")
    print(f"[cache] 合计 {_mb(rep['total_bytes'])} / {rep['files']} 个文件")
    print("[cache] 按族：")
    for k, v in rep["groups"].items():
        print(f"    {k:<20s} {v['files']:>3d} 个  {_mb(v['bytes']):>12s}")
    print("[cache] 最大的文件：")
    for sz, name in rep["top"]:
        print(f"    {_mb(sz):>12s}  {name}")

    plan = BC.prune_plan(keep=args.keep, prefixes=prefixes)
    print(f"\n[cache] 清理计划（族前缀 {','.join(prefixes)}，每族保留 {args.keep} 份）：")
    tot_del = 0
    for k, v in plan["families"].items():
        tot_del += v["delete_bytes"]
        print(f"    {k:<20s} 共 {v['total']} 份 → 保留 {len(v['keep'])} / 删 {v['delete_n']}"
              f"（{_mb(v['delete_bytes'])}）")
        for n in v["keep"]:
            print(f"        保留  {n}")
        for p in plan["delete"]:
            if BC.group_key(p.name) == k:
                print(f"        待删  {p.name}")
    print(f"[cache] 预计释放 {_mb(tot_del)}")

    if not args.yes:
        print("\n[cache] 这是 dry-run，未删除任何文件。"
              "确认无误后加 `--yes` 执行。")
        return 0

    res = BC.prune_cache(keep=args.keep, prefixes=prefixes, dry_run=False)
    print(f"\n[cache] 已删除 {len(res['deleted'])} 个文件，释放 {_mb(res['freed_bytes'])}")
    rep2 = BC.cache_report()
    print(f"[cache] 清理后合计 {_mb(rep2['total_bytes'])} / {rep2['files']} 个文件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
