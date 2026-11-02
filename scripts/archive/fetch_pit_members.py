#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""PIT 成分抓取：指数**月度历史权重** → 逐期成分集合（point-in-time）。

## 为什么需要它（2026-10-18 R9 后续）

回测 universe 用的是 `portfolio_themes_40.pkl` —— **当前**题材成分快照（vintage 2026-09-30），
却回算到 2024-01，属**前视偏差**。MEMORY 事实 9 已把绝对收益降级为相对结论。

`pro.ths_member` **只返回当前成分**（无 `trade_date`），所以同花顺题材级历史成分**拿不到**。
但实测 `pro.index_weight` 对**中证主题指数**返回月度历史权重，且成分确实随时间换血
（`931865.CSI` 半导体：2024-01 vs 2026-06 Jaccard **50.9%**）⇒ **这是真 PIT**。

## 支持的指数（2026-10-18 实测）

| 类别 | 代码 | 每期成分数 |
|:--|:--|--:|
| 中证主题 | `930599.CSI` 军工 | 200 |
| 中证主题 | `931079.CSI` 5G通信 | 50 |
| 中证主题 | `931071.CSI` 新能源 | 50 |
| 中证主题 | `931865.CSI` 半导体 | 40 |
| 中证主题 | `399989.SZ` 医疗 | 50 |
| 中证行业 | `000928.SH` 能源 | 24 |
| 宽基 | `000300.SH` / `000905.SH` / `000852.SH` / `399303.SZ` | 300/500/1000/2000 |

**不支持**：`885xxx.TI` / `886xxx.TI`（同花顺题材）、`801xxx.SI`（申万）—— 全返 0 条。

## 产物

`data/backtest/cache/pit_<code>_<start>_<end>.pkl`：`dict[date_str] -> set(con_code)`
+ sidecar `.vintage`（抓取时点、参数、每期成分数）—— 同 MEMORY 事实 10：
**成分快照缓存必须带时点 sidecar**，否则陈旧快照会被当成最新。

用法：
    python scripts/fetch_pit_members.py --code 931865.CSI
    python scripts/fetch_pit_members.py --code 931865.CSI --check
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"


def month_ranges(start: str, end: str) -> list[tuple[str, str]]:
    """按自然月切 [`start`, `end`]（8 位）。"""
    y0, m0 = int(start[:4]), int(start[4:6])
    y1, m1 = int(end[:4]), int(end[4:6])
    out, y, m = [], y0, m0
    while (y, m) <= (y1, m1):
        first = f"{y:04d}{m:02d}01"
        last = f"{y:04d}{m:02d}31"
        out.append((max(first, start), min(last, end)))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def fetch(pro, code: str, start: str, end: str) -> tuple[dict[str, set], list[dict]]:
    """逐月拉权重，取**该月最后一个 trade_date** 的成分集合。"""
    snaps: dict[str, set] = {}
    log: list[dict] = []
    for s, e in month_ranges(start, end):
        try:
            df = pro.index_weight(index_code=code, start_date=s, end_date=e)
        except Exception as exc:  # noqa: BLE001
            log.append({"window": [s, e], "n": 0, "err": f"{type(exc).__name__}: {str(exc)[:60]}"})
            continue
        if df is None or not len(df):
            log.append({"window": [s, e], "n": 0, "err": "empty"})
            continue
        last = str(df["trade_date"].max())
        members = set(df[df["trade_date"] == last]["con_code"].astype(str))
        # 同一个月若有多个快照日，只保留最后一天（PIT 语义：该月可用最新一份）
        snaps[last] = members
        log.append({"window": [s, e], "snapshot": last, "n": len(members)})
    return snaps, log


def main() -> int:
    ap = argparse.ArgumentParser(
        description="抓取指数月度历史成分（PIT）。★ 起止窗口**必须显式指定** —— "
                    "纪律 13：不得硬编码日期默认值（硬编码会在跨年后静默返回旧窗口）。")
    ap.add_argument("--code", required=True, help="指数代码，如 931865.CSI")
    ap.add_argument("--start", required=True, help="起始日（8 位），必传")
    ap.add_argument("--end", required=True, help="结束日（8 位），必传")
    ap.add_argument("--check", action="store_true", help="打印逐期成分数与相邻期 Jaccard")
    args = ap.parse_args()
    for k in ("start", "end"):
        v = getattr(args, k)
        if not (len(v) == 8 and v.isdigit()):
            ap.error(f"--{k} 必须是 8 位数字（如 20240101），收到 {v!r}")
    if args.start > args.end:
        ap.error("--start 不得晚于 --end")

    from datahub.rate_limit import get_pro
    pro = get_pro()

    code, start, end = args.code, args.start, args.end
    snaps, log = fetch(pro, code, start, end)
    got = sum(1 for r in log if r.get("n"))
    print(f"[pit] {code} {start}~{end}：请求 {len(log)} 个月，命中 {got} 期")
    if not got:
        print("[pit] ✗ 全部为空 —— 该指数不在 index_weight 支持范围"
              "（已知：885/886xxx.TI 与 801xxx.SI 不支持）")
        return 1

    tag = code.replace(".", "")
    out = CACHE / f"pit_{tag}_{start}_{end}.pkl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "wb") as fh:
        pickle.dump(dict(sorted(snaps.items())), fh)

    dates = sorted(snaps)
    counts = [len(snaps[d]) for d in dates]
    meta = {
        "code": code, "start": start, "end": end,
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "n_periods": len(dates), "first": dates[0], "last": dates[-1],
        "n_members_min": min(counts), "n_members_max": max(counts),
        "n_members_median": sorted(counts)[len(counts) // 2],
        "windows": log,
        "note": "月度快照，取该月最后一个 trade_date；PIT 使用时须取 '日 D 之前最近一期'",
    }
    side = out.with_suffix(".pkl.vintage")
    side.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[pit] ✓ 落盘 {out.relative_to(ROOT)}（{len(dates)} 期，"
          f"成分 {min(counts)}~{max(counts)} 只）")
    print(f"[pit] ✓ sidecar {side.name}（含抓取时点，防陈旧误用）")

    if args.check:
        print()
        print(f"{'快照日':<12}{'成分数':>8}{'与上期重合':>13}")
        prev = None
        for d in dates:
            cur = snaps[d]
            if prev is None:
                print(f"{d:<12}{len(cur):>8}{'—':>13}")
            else:
                j = len(cur & prev) / len(cur | prev) * 100
                print(f"{d:<12}{len(cur):>8}{j:>12.1f}%")
            prev = cur
        a, b = snaps[dates[0]], snaps[dates[-1]]
        print(f"\n首末对比 {dates[0]}↔{dates[-1]}：Jaccard "
              f"{len(a & b)/len(a | b)*100:.1f}%（越低说明成分换血越多）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
