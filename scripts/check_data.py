#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""日线缓存体检与清洗 + ★ 上游内容合理性闸门。

两段体检（默认**都跑**）
------------------------
① **日线 OHLC**（原功能）：`datahub/daily_history.py` 的 OHLC 校验是**新增**的：
   在此之前写入的 487 个 `data/daily/*.json` 可能已经含坏值。这些坏值不会报错，
   只会让 ATR / 支撑位 / 买区静默偏移。本脚本遍历全部缓存，报告并可选地原地修复。
② ★ **上游内容闸门**（P1-1，2026-10-04）：`data/limit_up/ladder_*.json`、
   `data/news/news_*.jsonl`、`data/member_snapshots/ths_*.json`、
   `data/stages/stage_*.json` 的**内容级**合理性。
   为什么必须有：①只管 `data/daily/*.json` 的 OHLC，`scripts/smoke.py` 只管
   theme_pick ↔ playbook 的**跨模块一致性**，**两者都不检查「上游数据本身是否合理」**
   —— 而这正是真出过的事故：`ladder_20260930.json` 曾是 **0 涨停**的坏版本
   （文件存在、能解析、字段齐全、**内容无效**），一路穿过所有步骤照常出报告。
   `daily_guard` 解决「**没跑**」，解决不了「**跑了但喂进来的是坏数据**」。

用法
----
  # 体检两段（只读，不改任何文件）
  E:/anaconda3/python.exe scripts/check_data.py

  # 只跑上游内容闸门（★ 建议在每日任务里做前置门；退出码 1 = 有内容问题）
  E:/anaconda3/python.exe scripts/check_data.py --upstream-only
  E:/anaconda3/python.exe scripts/check_data.py --upstream-only --date 20260930

  # 体检并清洗日线（原地重写，剔除不合格行）
  E:/anaconda3/python.exe scripts/check_data.py --fix --daily-only

  # 只看汇总，不逐条打印
  E:/anaconda3/python.exe scripts/check_data.py --quiet

退出码：**0 = 无问题；1 = 有脏行或有内容问题**（可用于 fail-closed 门）。

★ 职责边界：本脚本只管**内容**。文件在不在 → `daily_guard`（漏跑）与
  `check_freshness`（新鲜度）；跨模块一致性 → `scripts/smoke.py`。
★ 安全：`--fix` 前会自动备份到 `data/daily_backup_<时间戳>/`，
  `--fix` 会剔除坏行但**不会**删除文件。上游闸门**只报告、不修复**。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DAILY_DIR, DATA_DIR, LIMIT_UP_DIR, NEWS_DIR  # noqa: E402
from datahub.daily_history import _qc_reason  # noqa: E402

# ★ P1-1（2026-10-04）上游内容合理性闸门 —— 目录常量。
#   这两个目录**不在** config.settings 里，此处刻意不重抄路径字符串的语义，
#   而是照搬其定义并**用自检锁**保证与源模块一致（见 selftest「上游闸门·目录同源」）：
#     · data/stages/            ← quant/limit_up/stage.py: STAGE_DIR
#     · data/member_snapshots/  ← scripts/snapshot_members.py: SNAP_DIR
STAGE_DIR = DATA_DIR / "stages"
MEMBER_DIR = DATA_DIR / "member_snapshots"

# news 去重比阈值：`dedup_key` 去重后 / 总行数。
# 实测基线 09-29 = 1.000、09-30 = 1.000（正常应接近 1）。
# 取值 0.5 留足余量，同时能抓住「一条转载使 count 虚高 9 倍」（比值会掉到 ~0.11）。
NEWS_DEDUP_MIN_RATIO = 0.5


# ================================================================ 上游内容闸门
# ★ 为什么必须有这一层（P1-1，2026-10-04）
#   `scan()` 只校验 `data/daily/*.json` 的 **OHLC 合理性**；
#   `scripts/smoke.py` 校验的是 theme_pick ↔ playbook 的 **跨模块一致性**。
#   **两者都不检查「上游数据本身是否合理」** —— 而这正是真出过的事故：
#   `ladder_20260930.json` 曾是 **0 涨停**的坏版本（文件存在、能解析、字段齐全、
#   内容无效），一路穿过所有步骤照常出报告。
#   `daily_guard` 解决「**没跑**」，解决不了「**跑了但喂进来的是坏数据**」。
_VALID_STAGES: set[str] | None = None


def _valid_stages() -> set[str]:
    """★ 阶段白名单必须与 `quant.limit_up.stage.STAGE_META` **同源**。

    （不得在本文件重抄一份 —— 否则 stage.py 加一档，这里就会静默把新档判成非法。）
    """
    global _VALID_STAGES
    if _VALID_STAGES is None:
        from quant.limit_up.stage import STAGE_META
        _VALID_STAGES = set(STAGE_META)
    return _VALID_STAGES


def _date_part(name: str, prefix: str, suffix: str) -> str | None:
    """从文件名里取日期并**归一到 `YYYYMMDD`**；不合格返回 None。

    ★ 必须同时接受两种命名（实测踩坑）：
      · `ladder_20260930.json` / `ths_20260930.json` / `stage_20260929.json` → 8 位数字；
      · `news_2026-09-30.jsonl` → **ISO `YYYY-MM-DD`**（news 是唯一走 ISO 命名的）。
      第一版只认 8 位数字 ⇒ news 被**全部跳过**、报「文件 0」却显示 ✓（静默漏检）。
    ★ 同时必须剥掉 `.fingerprint` / `.pre-rerun.bak` 等旁挂文件 ——
      否则会把 `ladder_20260930.pre-rerun.bak.json` 当成正式产物。
    """
    if not (name.startswith(prefix) and name.endswith(suffix)):
        return None
    mid = name[len(prefix):-len(suffix)]
    if len(mid) == 8 and mid.isdigit():
        return mid
    if len(mid) == 10 and mid[4] == "-" and mid[7] == "-":
        d = mid.replace("-", "")
        return d if d.isdigit() else None
    return None


def _read_json(p: Path):
    """读 JSON —— 这里**故意不吞异常**：体检的对象就是坏文件，坏了必须炸出来。"""
    return json.loads(p.read_text(encoding="utf-8"))


def check_ladder(p: Path) -> tuple[list[str], dict]:
    """涨停梯队的**内容**合理性（不只看文件在不在）。"""
    d = _read_json(p)
    ov = d.get("overview") or {}
    ladders = d.get("ladders") or []
    total = ov.get("total_limit_up")
    dist = ov.get("board_distribution") or {}
    stats = {"total_limit_up": total, "n_ladders": len(ladders)}
    probs: list[str] = []
    if not isinstance(total, int) or total <= 0:
        probs.append(f"total_limit_up={total!r} 非正数 —— "
                     "**文件存在/能解析/字段齐全但内容无效**（真出过的事故）")
    if not ladders:
        probs.append("ladders 为空（有涨停却无梯队明细 ⇒ 结构不完整）")
    # ★ 内部计数必须自洽：三个独立来源都要等于 total_limit_up
    if isinstance(total, int) and total > 0 and ladders:
        s_cnt = sum(int(x.get("limit_count") or 0) for x in ladders)
        s_row = sum(len(x.get("rows") or []) for x in ladders)
        s_dis = sum(int(v or 0) for v in dist.values()) if dist else None
        stats.update({"sum_limit_count": s_cnt, "sum_rows": s_row,
                      "sum_board_dist": s_dis})
        if s_cnt != total:
            probs.append(f"sum(limit_count)={s_cnt} ≠ total_limit_up={total}（计数矛盾）")
        if s_row != total:
            probs.append(f"sum(len(rows))={s_row} ≠ total_limit_up={total}（明细矛盾）")
        if s_dis is not None and s_dis != total:
            probs.append(f"sum(board_distribution)={s_dis} ≠ total_limit_up={total}"
                         "（连板分布矛盾）")
    if isinstance(total, int) and total > 0 and not dist:
        probs.append("board_distribution 缺失（有涨停却无连板分布）")
    return probs, stats


def check_news(p: Path) -> tuple[list[str], dict]:
    """消息文件：条数 > 0 且 `dedup_key` 去重比 ≥ 阈值。"""
    lines = [ln for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    n = len(lines)
    keys: list[str] = []
    bad_lines = 0
    for ln in lines:
        try:
            o = json.loads(ln)
        except json.JSONDecodeError:
            bad_lines += 1
            continue
        k = o.get("dedup_key")
        if k:
            keys.append(str(k))
    uniq = len(set(keys))
    ratio = (uniq / n) if n else 0.0
    stats = {"lines": n, "uniq_dedup_key": uniq, "dedup_ratio": round(ratio, 4),
             "bad_lines": bad_lines}
    probs: list[str] = []
    if n == 0:
        probs.append("文件 0 行（抓取失败会被下游当成「今日无消息」静默吃掉）")
        return probs, stats
    if bad_lines:
        probs.append(f"有 {bad_lines} 行 JSON 解析失败")
    if uniq == 0:
        probs.append("全部行都没有 dedup_key（去重键缺失 ⇒ 跨源重复无法消除）")
    elif ratio < NEWS_DEDUP_MIN_RATIO:
        probs.append(f"去重比 {ratio:.3f} < 阈值 {NEWS_DEDUP_MIN_RATIO}"
                     f"（{n} 行仅 {uniq} 个去重键 —— 去重疑似失效，"
                     "实测「一条转载使 count 虚高 9 倍」会把结论方向搞反）")
    return probs, stats


def check_member(p: Path) -> tuple[list[str], dict]:
    """成分快照：概念数、成分数 > 0，且 `n_themes` 与明细一致。"""
    d = _read_json(p)
    themes = d.get("themes") or {}
    n_themes = d.get("n_themes")
    total = sum(len(v or []) for v in themes.values())
    stats = {"n_themes": n_themes, "len_themes": len(themes), "total_members": total}
    probs: list[str] = []
    if not isinstance(n_themes, int) or n_themes <= 0:
        probs.append(f"n_themes={n_themes!r} 非正数")
    if not themes:
        probs.append("themes 为空（成分快照无内容）")
    if isinstance(n_themes, int) and n_themes != len(themes):
        probs.append(f"n_themes={n_themes} ≠ len(themes)={len(themes)}（自述与明细矛盾）")
    empty = sorted(k for k, v in themes.items() if not v)
    if empty:
        probs.append(f"{len(empty)} 个概念成分为空：{'、'.join(empty[:5])}")
    if themes and total == 0:
        probs.append("所有概念的成分都是空列表（快照无效）")
    return probs, stats


def check_stages(p: Path) -> tuple[list[str], dict]:
    """题材阶段：`stage` 必须在白名单内，且 `buy_allowed` 与 `STAGE_META` 一致。"""
    d = _read_json(p)
    if not isinstance(d, dict):
        return ["顶层不是对象（应为 {题材: 记录}）"], {}
    from quant.limit_up.stage import STAGE_META
    valid = _valid_stages()
    bad_stage = sorted({str(v.get("stage")) for v in d.values()
                        if isinstance(v, dict) and v.get("stage") not in valid})
    mismatch = []
    for k, v in d.items():
        if not isinstance(v, dict):
            continue
        st = v.get("stage")
        if st in STAGE_META:
            expect = STAGE_META[st][1]
            if v.get("buy_allowed") is not None and bool(v["buy_allowed"]) != expect:
                mismatch.append(f"{k}({st}: buy_allowed={v.get('buy_allowed')}≠{expect})")
    stats = {"n_themes": len(d), "stages": sorted({str(v.get("stage"))
                                                   for v in d.values()
                                                   if isinstance(v, dict)})}
    probs: list[str] = []
    if not d:
        probs.append("文件为空对象（无任何题材阶段）")
    if bad_stage:
        probs.append(f"非法 stage 值 {bad_stage}（合法：{sorted(valid)}）"
                     " —— 写错**不报错**、下游静默当「非可买」处理")
    if mismatch:
        probs.append(f"buy_allowed 与 STAGE_META 矛盾：{'；'.join(mismatch[:4])}")
    return probs, stats


_UPSTREAM_SPECS = (
    ("ladder", LIMIT_UP_DIR, "ladder_", ".json", check_ladder),
    ("news", NEWS_DIR, "news_", ".jsonl", check_news),
    ("member", MEMBER_DIR, "ths_", ".json", check_member),
    ("stages", STAGE_DIR, "stage_", ".json", check_stages),
)


def check_upstream(date: str | None = None) -> dict:
    """四类上游产物的**内容级**体检。返回 {类别: {"files": [...], "problems": [...]}}。

    `date` 给定则只查该交易日（YYYYMMDD；news 文件名是 ISO `YYYY-MM-DD`，会自动归一）。
    """
    out: dict = {}
    for kind, d, prefix, suffix, fn in _UPSTREAM_SPECS:
        rows: list[dict] = []
        if not d.exists():
            out[kind] = {"dir": str(d), "files": [], "problems": [f"目录不存在：{d}"]}
            continue
        for p in sorted(d.glob(f"{prefix}*{suffix}")):
            dt = _date_part(p.name, prefix, suffix)
            if dt is None:
                continue  # 旁挂 / 备份文件，跳过
            if date and dt != date:
                continue
            try:
                probs, stats = fn(p)
            except Exception as e:  # noqa: BLE001
                probs, stats = [f"读取/解析失败：{type(e).__name__}: {str(e)[:80]}"], {}
            rows.append({"date": dt, "file": p.name, "problems": probs, "stats": stats})
        out[kind] = {"dir": str(d), "files": rows,
                     "problems": [f"{r['file']}：{x}" for r in rows for x in r["problems"]]}
    return out


def _print_upstream(date: str | None = None) -> int:
    """打印上游内容闸门报告。返回 0 = 全通过；1 = 有内容问题（可用于 fail-closed 门）。"""
    res = check_upstream(date)
    n_problems = 0
    print("=" * 62)
    print("上游内容合理性闸门" + (f"（{date}）" if date else "（全部）"))
    print("=" * 62)
    for kind, info in res.items():
        n_files = len(info["files"])
        probs = info["problems"]
        n_problems += len(probs)
        if probs:
            mark = f"✗ {len(probs)}"
        elif n_files == 0 and date:
            # ★ 不判：本闸门只管「**内容**是否合理」；文件在不在是 `daily_guard`
            #   （漏跑）与 `check_freshness`（新鲜度）的职责。此处标「—」而非「✓」，
            #   免得读成「该日上游全绿」（实测踩坑：news 因命名不匹配被全部跳过，
            #   却照样显示 ✓ —— 静默漏检）。
            mark = "—"
        else:
            mark = "✓"
        print(f"[{mark}] {kind:<7} 文件 {n_files:<3} {info['dir']}")
        if n_files == 0 and date:
            print(f"        · 该日（{date}）无文件 ⇒ 不判（存在性由 daily_guard 负责）")
        for r in info["files"]:
            if r["problems"]:
                for x in r["problems"]:
                    print(f"        · {r['file']}：{x}")
            else:
                s = r["stats"]
                extra = ""
                if kind == "ladder":
                    extra = f"涨停 {s.get('total_limit_up')} / 题材 {s.get('n_ladders')}"
                elif kind == "news":
                    extra = f"{s.get('lines')} 行 / 去重比 {s.get('dedup_ratio')}"
                elif kind == "member":
                    extra = f"概念 {s.get('len_themes')} / 成分 {s.get('total_members')}"
                elif kind == "stages":
                    extra = f"题材 {s.get('n_themes')} / 阶段 {','.join(s.get('stages') or [])}"
                print(f"        · {r['file']}：{extra}")
    print()
    if n_problems:
        print(f"✗ 上游内容发现 {n_problems} 个问题。"
              "这类问题**不会报错**，只会让下游静默用坏数据/坏阶段出报告。")
    else:
        print("✓ 四类上游产物内容合理性全部通过。")
    return 1 if n_problems else 0


def _print_daily(r: dict) -> int:
    """打印日线 OHLC 体检报告。返回 0 = 无脏行；1 = 有脏行。"""
    print("=" * 62)
    print(f"日线缓存体检{'（已清洗）' if r['fixed'] else '（只读模式）'}")
    print("=" * 62)
    print(f"扫描文件   {r['total_files']}")
    print(f"总行数     {r['total_rows']:,}")
    if not r["bad_rows"]:
        print("脏数据行   0")
        print()
        print("✓ 全部缓存通过 OHLC 合理性校验。")
        return 0
    pct = r["bad_rows"] / max(r["total_rows"], 1) * 100
    print(f"脏数据行   {r['bad_rows']:,}  ({pct:.3f}%)")
    print(f"涉及文件   {len(r['bad_files'])}")
    print()
    print("问题分布：")
    for k, v in sorted(r["reasons"].items(), key=lambda x: -x[1]):
        print(f"  {v:>6}  {k}")
    print()
    print("问题文件（最多 20 个）：")
    for name, n, bad, why in r["bad_files"][:20]:
        if n < 0:
            print(f"  {name}: {why[0]}")
        else:
            print(f"  {name}: {bad}/{n} 行 — {'; '.join(why)}")
    if len(r["bad_files"]) > 20:
        print(f"  ... 另有 {len(r['bad_files']) - 20} 个文件")
    print()
    if r["fixed"]:
        print(f"已清洗。备份：{r['backup_dir']}")
    else:
        print("未做修改。确认无误后加 --fix 清洗。")
    return 1


def main() -> int:
    """CLI：日线缓存体检 + 上游内容合理性闸门（默认**两段都跑**）。

    返回码按位或：任一段有问题即非 0 ⇒ 可直接当每日流水线的前置门。
    ★ `--upstream-only` 是每日任务里的推荐用法（只判内容有效性，不动缓存）。
    """
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true", help="清洗并原地重写（会先备份）")
    ap.add_argument("--quiet", action="store_true", help="不逐文件打印")
    ap.add_argument("--date", default=None,
                    help="只查该交易日（YYYYMMDD）；不给则查全部")
    ap.add_argument("--daily-only", action="store_true", help="只跑日线 OHLC 体检")
    ap.add_argument("--upstream-only", action="store_true",
                    help="只跑上游内容合理性闸门（★ 建议在每日任务里做前置门）")
    args = ap.parse_args()

    rc = 0
    # ★ 默认**两段都跑**：只查日线会漏掉「上游内容坏了」（真出过的事故）。
    if not args.daily_only:
        rc |= _print_upstream(args.date)
    if not args.upstream_only:
        r = scan(fix=args.fix, quiet=args.quiet)
        rc |= _print_daily(r)
    return rc


def scan(fix: bool = False, quiet: bool = False) -> dict:
    """逐文件体检日线缓存（OHLC 结构 + 涨跌幅 + 次新股豁免），可选备份后清洗。

    ★ `fix=True` 会**先备份**到 `data/daily_backup_<时间戳>/` 再原地重写。
    ★ 「次新股豁免」是必需的（首日无涨跌幅限制），否则新股数据会被全量误删。
    """
    files = sorted(DAILY_DIR.glob("*.json"))
    total_files = len(files)
    total_rows = 0
    bad_rows = 0
    bad_files: list[tuple[str, int, int, list[str]]] = []
    reasons: Counter = Counter()
    backup_dir: Path | None = None

    if fix:
        backup_dir = DAILY_DIR.parent / f"daily_backup_{datetime.now():%Y%m%d_%H%M%S}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        print(f"[fix] 备份目录：{backup_dir}", file=sys.stderr)

    for p in files:
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            bad_files.append((p.name, -1, -1, [f"JSON 解析失败: {str(e)[:60]}"]))
            continue
        if not isinstance(rows, list):
            bad_files.append((p.name, -1, -1, ["顶层不是列表"]))
            continue

        total_rows += len(rows)
        # ★ 先按日期升序，索引用于次新股豁免（上市前 5 日不受 ±11% 限制）
        rows_sorted = sorted(rows, key=lambda x: str(x.get("trade_date") or "")
                             if isinstance(x, dict) else "")
        good, local_bad = [], []
        for i, r in enumerate(rows_sorted):
            if not isinstance(r, dict):
                local_bad.append("行不是对象")
                continue
            why = _qc_reason(r, idx=i)
            if why is None:
                good.append(r)
            else:
                local_bad.append(why)
                reasons[why.split("(")[0].strip()] += 1

        if local_bad:
            bad_rows += len(local_bad)
            bad_files.append((p.name, len(rows), len(local_bad),
                              sorted(set(local_bad))[:3]))
            if fix:
                shutil.copy2(p, backup_dir / p.name)
                p.write_text(json.dumps(good, ensure_ascii=False), encoding="utf-8")
                if not quiet:
                    print(f"[fix] {p.name}: 剔除 {len(local_bad)}/{len(rows)} 行",
                          file=sys.stderr)

    return {"total_files": total_files, "total_rows": total_rows,
            "bad_rows": bad_rows, "bad_files": bad_files,
            "reasons": dict(reasons), "backup_dir": backup_dir,
            "fixed": fix}


if __name__ == "__main__":
    sys.exit(main())
