#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块特征面板 —— 把已落盘的国金板块诊断整理成「每板块一行」的数据表。

## 这个脚本解决什么问题

`fetch_guojin_sector.py` 一次只处理一个板块，产物是 `norm_diagnosis_HY0024BK_1953.json`
这种**单板块**文件。自己的量化系统要用，得逐个打开、逐个字段拼——这正是最容易
拼错口径的地方（T-1 与实时混算、缺失当 0）。

本脚本把它们合成一张表：**一行一个板块，列是原样字段**，附带口径元数据，
供上层系统按自己的规则取用。

## ★ 本脚本明确不做的事（越界即错）

| 不做 | 原因 |
|---|---|
| 不排序（除代码字典序） | 排序＝给优先级；代码字典序只是**确定性**，不代表任何强弱 |
| 不打分、不加权、不合成指标 | 合成即引入未经验证的口径 |
| 不筛选（不剔除"热度不够"的板块） | 筛选阈值属于使用者系统的规则，不由数据层代设 |
| 不产出买卖信号 | 本层只提供数据 |

⇒ 输出的 `meta` 里固定写 `"ranking": "none"` / `"scoring": "none"` /
  `"filtering": "none"`，任何一个变成别的值都属于改了本层定位。

## 输入 → 输出

```
data/sector/<YYYYMMDD>/norm_diagnosis_*.json   （fetch_guojin_sector collect 落的）
        ↓
data/sector/<YYYYMMDD>/features_<YYYYMMDD>.json + .fingerprint
```

列（全部**原样搬运**，缺失写 `null`，**不填 0**）：

| 列 | 来源字段 | 口径 |
|---|---|---|
| `gj_code` / `name` / `level` | norm 的 `block_code` / `name` / `level` | 静态 |
| `block_type` | `block_type` | 概念/行业 |
| `hot_type` | `hot_type`（`blockHotType`） | 三档枚举；空数组表示当日未给标签 |
| `pct` / `amount` / `turnover_rate` / `main_net_inflow` | `quote` | **实时快照** |
| `rise` / `fall` / `total` / `limit_up` | `quote` | 实时快照（成分家数） |
| `limit_up_cnt` / `max_consecutive` / `ret5d_pct2y` | `block_return_t1` | **T-1** |
| `turnover_pct2y` / `mv_pct2y` | `amount_t1` | **T-1** |
| `net_profit_growth` / `oper_rev_growth` | `financial_t1` | **T-1**（最新报告期） |

用法：

```bash
E:/anaconda3/python.exe scripts/snapshot_block_features.py --date 20261112
E:/anaconda3/python.exe scripts/snapshot_block_features.py --date 20261112 --print
```
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from datahub import freeze  # noqa: E402
from quant.sector.guojin_blocks import LEVEL_BY_PREFIX  # noqa: E402

SECTOR_DIR = ROOT / "data" / "sector"

#: 列 → (norm 分组, 源字段)。分组名与 `_norm_diagnosis` 的键一一对应。
COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("pct", "quote", "PercentChange"),
    ("amount", "quote", "Amount"),
    ("turnover_rate", "quote", "TurnoverRate"),
    ("main_net_inflow", "quote", "MainNetInflowAmount"),
    ("rise", "quote", "RiseCount"),
    ("fall", "quote", "FallCount"),
    ("total", "quote", "TotalCount"),
    ("limit_up", "quote", "LimitUpCount"),
    ("limit_up_cnt", "block_return_t1", "limitUpCnt"),
    ("max_consecutive", "block_return_t1", "maxConsecutiveLimit"),
    ("ret5d_pct2y", "block_return_t1", "ret5dPct2y"),
    ("turnover_pct2y", "amount_t1", "turnoverPercentile2y"),
    ("mv_pct2y", "amount_t1", "marketValuePercentile2y"),
    ("net_profit_growth", "financial_t1", "netProfitGrowthRate"),
    ("oper_rev_growth", "financial_t1", "operRevGrowthRate"),
)


def _num(v):
    """把国金返回的字符串数值转 float；空/None 一律 None（**不填 0**）。

    ★ 为什么强调不填 0：`limitUpCnt=0` 是"确实没有涨停"，`None` 是"没拿到"。
      两者混同会让下游把缺失当成极冷板块，直接错杀。
    """
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_rows(date: str) -> list[dict]:
    """读取当日全部 `norm_diagnosis_*.json`，按板块代码升序（仅确定性，非优先级）。"""
    day = SECTOR_DIR / date
    files = sorted(day.glob("norm_diagnosis_*.json")) if day.exists() else []
    rows: list[dict] = []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        row = {
            "gj_code": d.get("block_code") or "",
            "name": d.get("name"),
            # 诊断接口不返回 level，用 gjCode 前缀按国金口径静态映射（HZ=一级/HY=二级）；
            # 映射本身是常量表，不是对数据的推断。
            "level": d.get("level") or LEVEL_BY_PREFIX.get(
                str(d.get("block_code") or "").split(".")[0][:2].upper(), ""),
            "block_type": d.get("block_type") or "",
            "hot_type": list(d.get("hot_type") or []),
            "as_of": d.get("fetched_at"),
            "src_norm": f.name,
        }
        for col, group, key in COLUMNS:
            row[col] = _num((d.get(group) or {}).get(key))
        rows.append(row)
    rows.sort(key=lambda r: r["gj_code"])
    return rows


def build(date: str, out: Path | None = None) -> dict:
    """组装并封存面板；返回面板 dict（同时写盘）。"""
    rows = load_rows(date)
    codes = [r["gj_code"] for r in rows]
    panel = {
        "meta": {
            "source": "国金证券 MCP（block_analysis_data 归一产物）",
            "as_of_date": date,
            "count": len(rows),
            "duplicate_codes": sorted({c for c in codes if codes.count(c) > 1}),
            "ranking": "none",        # 除代码字典序外不排序
            "scoring": "none",        # 不打分、不加权
            "filtering": "none",      # 不筛选
            "signal": "none",         # 不产出买卖信号
            "null_policy": "缺失写 null，不填 0",
            "t1_columns": ["limit_up_cnt", "max_consecutive", "ret5d_pct2y",
                           "turnover_pct2y", "mv_pct2y",
                           "net_profit_growth", "oper_rev_growth"],
            "quote_columns": ["pct", "amount", "turnover_rate", "main_net_inflow",
                              "rise", "fall", "total", "limit_up"],
        },
        "rows": rows,
    }
    p = out or (SECTOR_DIR / date / f"features_{date}.json")
    status, info = freeze.frozen_write_json(
        p, panel, label="国金板块特征面板", artifact_date=date)
    panel["_freeze"] = {"status": status, **info, "path": str(p.relative_to(ROOT))}
    return panel


def main() -> int:
    """CLI 入口：`--date` 必填；`--print` 打印面板摘要（不打印行情明细）。"""
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="把已落盘的板块诊断合成一行一板块的特征面板")
    ap.add_argument("--date", required=True, help="YYYYMMDD")
    ap.add_argument("--print", action="store_true", help="打印摘要")
    a = ap.parse_args()

    panel = build(a.date)
    m = panel["meta"]
    if not a.print:
        print(json.dumps({**m, "_freeze": panel["_freeze"]}, ensure_ascii=False))
        return 0

    print(f"面板 {m['as_of_date']}：{m['count']} 个板块")
    if m["duplicate_codes"]:
        print(f"⚠ 重复代码：{m['duplicate_codes']}")
    print(f"{'代码':<12}{'名称':<12}{'级别':<6}{'热度标签':<12}{'涨跌幅':>8}")
    for r in panel["rows"]:
        hot = "/".join(r["hot_type"]) or "—"
        pct = "—" if r["pct"] is None else f"{r['pct']:+.2f}"
        print(f"{r['gj_code']:<12}{str(r['name'] or '—'):<12}{r['level']:<6}{hot:<12}{pct:>8}")
    print(f"\n封存：{panel['_freeze']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
