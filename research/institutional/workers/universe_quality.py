#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Universe 环节：Piotroski 质量分（9 项近似 F-score，机构做法）。

数据源
------
`data/backtest/cache/fina_ext_panel.pkl`（scripts/fetch_fina_ext.py 产出）
    {"cols": [40 个财务字段名],
     "rows": {code: [[ann_date, v1..v40], ...]},   # 按 ann_date 升序
     "fetched_at": ..., "fin_cols": ..., "periods": [...]}
可选辅助：`fin_panel.pkl`（绝对净利润 n_income_attr_p，仅用于「无增发」项）。

9 项打分（每项 0/1，字段缺失记 0.5 中性）
------------------------------------------
  1 ROA > 0                     roa（缺失时回落 roa_yearly，银行/券商常用该口径）
  2 经营现金流 > 0               ocfps
  3 ΔROA > 0                    roa 同比
  4 OCF > 净利润                 ocfps vs eps（同报告期每股口径，等价于 OCF vs NP）
  5 Δ资产负债率 < 0              debt_to_assets 同比
  6 Δ流动比率 > 0                current_ratio 同比
  7 Δ毛利率 > 0                  grossprofit_margin 同比
  8 Δ资产周转率 > 0              assets_turn 同比
  9 无增发                      股本 ≈ 归母净利 / eps，同比增幅 <= 3%

★ PIT 纪律（不得用未来数据）
  索引键是 **ann_date（公告日）**，同一天只取 `ann_date <= day` 的最近一条记录。
  「同比」配对用公告日间隔 300~450 天做约束（A 股定期报告公告日年际漂移范围内），
  找不到合法配对则该项记 0.5，绝不用未来报表、也不跨期硬凑。

用法
----
  E:/anaconda3/python.exe research/institutional/workers/universe_quality.py
  E:/anaconda3/python.exe research/institutional/workers/universe_quality.py --codes 600557.SH,603102.SH --out artifacts/workers/_smoke.json
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from bisect import bisect_right
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "data" / "backtest" / "cache"
FINA_FILE = CACHE / "fina_ext_panel.pkl"
FIN_FILE = CACHE / "fin_panel.pkl"
PE_FILE = CACHE / "pe_panel.pkl"
OUT_DEFAULT = ROOT / "artifacts" / "workers" / "universe_quality.json"

PASS_SCORE = 6          # >=6 视为质量通过（机构常用 7/9，这里按环境放宽）
YOY_MIN, YOY_MAX = 300, 450   # 同比配对的公告日间隔（天）
ISSUE_TOL = 0.03        # 股本同比增幅容忍度（<=3% 视为无增发）
MIN_UNIVERSE = 500      # 单日有效打分数少于此，不纳入通过率统计（避免覆盖爬坡期噪声）

ITEMS = ("roa_pos", "ocf_pos", "droa_pos", "ocf_gt_ni",
         "dlever_neg", "dcurr_pos", "dgm_pos", "dturn_pos", "no_issue")
ITEM_DESC = {
    "roa_pos": "ROA>0",
    "ocf_pos": "OCF>0",
    "droa_pos": "ΔROA>0",
    "ocf_gt_ni": "OCF>净利润",
    "dlever_neg": "Δ资产负债率<0",
    "dcurr_pos": "Δ流动比率>0",
    "dgm_pos": "Δ毛利率>0",
    "dturn_pos": "Δ资产周转率>0",
    "no_issue": "无增发",
}
NEUTRAL = 0.5


def _num(v):
    """转 float，NaN/None/非数值 -> None。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _load(path: Path, what: str) -> dict:
    if not path.exists():
        print(f"[uq] 缺少 {what}: {path}", file=sys.stderr)
        raise FileNotFoundError(str(path))
    try:
        with path.open("rb") as fh:
            return pickle.load(fh)
    except (pickle.UnpicklingError, EOFError, OSError) as e:
        print(f"[uq] 读取 {what} 失败（{type(e).__name__}: {e}）", file=sys.stderr)
        raise


def _idx(cols: list[str], need: list[str]) -> dict[str, int]:
    """字段名 -> 该字段在行内（去掉 ann_date 后）的位置。"""
    pos = {c: i for i, c in enumerate(cols)}
    miss = [c for c in need if c not in pos]
    if miss:
        print(f"[uq] 面板缺少字段 {miss}，对应项将记 0.5", file=sys.stderr)
    return {c: pos[c] for c in need if c in pos}


def _dedup_date(rows: list) -> list[tuple[str, list]]:
    """同一 ann_date 可能因跨报告期重复抓取出现多行：按公告日去重（后到覆盖）。"""
    by: dict[str, list] = {}
    for r in rows:
        if not r:
            continue
        ann = str(r[0] or "")
        if len(ann) != 8 or not ann.isdigit():
            continue
        by[ann] = r[1:]
    return sorted(by.items(), key=lambda kv: kv[0])


def _pick(rec: list, pos: dict, col: str):
    if col not in pos:
        return None
    j = pos[col]
    return _num(rec[j]) if j < len(rec) else None


def _roa(rec: list | None, pos: dict):
    """ROA：优先 roa，缺失回落 roa_yearly（银行/券商 roa 常为空）。"""
    if rec is None:
        return None
    v = _pick(rec, pos, "roa")
    return v if v is not None else _pick(rec, pos, "roa_yearly")


def _bucket(s: float) -> int:
    """0-9 分桶：缺失项记 0.5 会产生半档分，这里半档进位（非银行家舍入）。"""
    return min(9, max(0, int(s + 0.5)))


def _yoy_prev(dates: list[str], i: int) -> int | None:
    """找 i 的同比记录下标：公告日间隔落在 [YOY_MIN, YOY_MAX] 的最近一条。

    只向更早记录回看（i-1 .. ），保证不使用未来数据。
    """
    try:
        cur = datetime.strptime(dates[i], "%Y%m%d")
    except ValueError as e:
        print(f"[uq] 公告日格式异常 {dates[i]}（{e}），跳过该记录配対", file=sys.stderr)
        return None
    for k in range(i - 1, max(-1, i - 8), -1):
        try:
            gap = (cur - datetime.strptime(dates[k], "%Y%m%d")).days
        except ValueError:
            continue
        if gap < YOY_MIN:
            continue
        return k if gap <= YOY_MAX else None
    return None


def _score(rec: list, prev: list | None, pos: dict,
           np_by_ann: dict[str, float], ann: str, prev_ann: str | None) -> tuple[float, dict]:
    """返回 (0-9 分, 9 项明细)；字段缺失记 0.5。"""
    det: dict[str, float] = {}

    def put(key, val):        # val: True/False/None
        det[key] = NEUTRAL if val is None else (1.0 if val else 0.0)

    roa = _roa(rec, pos)
    ocfps = _pick(rec, pos, "ocfps")
    eps = _pick(rec, pos, "eps")
    put("roa_pos", None if roa is None else roa > 0)
    put("ocf_pos", None if ocfps is None else ocfps > 0)
    # 每股口径同报告期比较 ⇔ 绝对口径 OCF vs 归母净利（同股本约去）
    put("ocf_gt_ni", None if (ocfps is None or eps is None) else ocfps > eps)

    prev_roa = _roa(prev, pos)
    put("droa_pos", None if (roa is None or prev_roa is None) else roa > prev_roa)

    def dlt(col, higher_better):
        a = _pick(rec, pos, col)
        b = _pick(prev, pos, col) if prev is not None else None
        if a is None or b is None:
            return None
        return (a > b) if higher_better else (a < b)

    put("dlever_neg", dlt("debt_to_assets", False))
    put("dcurr_pos", dlt("current_ratio", True))
    put("dgm_pos", dlt("grossprofit_margin", True))
    put("dturn_pos", dlt("assets_turn", True))

    # 无增发：股本 ≈ 归母净利 / eps，同比增幅 <= ISSUE_TOL
    if prev is None or not prev_ann or eps is None:
        put("no_issue", None)
    else:
        prev_eps = _pick(prev, pos, "eps")
        np_c, np_p = np_by_ann.get(ann), np_by_ann.get(prev_ann)
        if (prev_eps is None or np_c is None or np_p is None
                or eps <= 0 or prev_eps <= 0 or np_c <= 0 or np_p <= 0):
            put("no_issue", None)
        else:
            growth = (np_c / eps) / (np_p / prev_eps) - 1.0
            put("no_issue", growth <= ISSUE_TOL)

    return sum(det.values()), det


def main() -> int:
    ap = argparse.ArgumentParser(description="Universe 质量分（Piotroski 9 项近似 F-score）")
    ap.add_argument("--codes", default="", help="逗号分隔股票代码，仅算这些（冒烟测试用）")
    ap.add_argument("--out", default=str(OUT_DEFAULT))
    ap.add_argument("--max-days", type=int, default=0, help=">0 时只算最近 N 个交易日（冒烟）")
    ap.add_argument("--skip-daily", action="store_true", help="跳过每日通过率（只算分布）")
    a = ap.parse_args()

    panel = _load(FINA_FILE, "fina_ext_panel")
    cols = list(panel.get("cols") or [])
    rows_all = panel.get("rows") or {}
    if not cols or not rows_all:
        print("[uq] fina_ext_panel 结构异常：缺 cols/rows", file=sys.stderr)
        return 2
    print(f"[uq] 面板 {len(rows_all)} 只 / {len(cols)} 字段 / fetched_at={panel.get('fetched_at')}",
          file=sys.stderr)

    pos = _idx(cols, ["roa", "roa_yearly", "ocfps", "eps", "debt_to_assets", "current_ratio",
                      "grossprofit_margin", "assets_turn"])

    # 可选：绝对净利润，只服务「无增发」项
    np_map: dict[str, dict[str, float]] = {}
    try:
        fin = _load(FIN_FILE, "fin_panel")
        for c, recs in fin.items():
            m = {}
            for r in recs:
                if len(r) >= 3:
                    v = _num(r[2])
                    if v is not None:
                        m[str(r[0])] = v
            if m:
                np_map[c] = m
        print(f"[uq] 辅助净利面板 {len(np_map)} 只（无增发项用）", file=sys.stderr)
    except FileNotFoundError:
        print("[uq] 无 fin_panel：无增发项全部记 0.5", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[uq] 读取 fin_panel 失败（{type(e).__name__}: {e}）：无增发项记 0.5", file=sys.stderr)

    if a.codes:
        want = [c.strip() for c in a.codes.split(",") if c.strip()]
        codes = [c for c in want if c in rows_all]
        missing = [c for c in want if c not in rows_all]
        if missing:
            print(f"[uq] 面板无这些代码 {missing}", file=sys.stderr)
    else:
        codes = list(rows_all.keys())
    if not codes:
        print("[uq] 无可算股票", file=sys.stderr)
        return 2

    # ---- 逐票逐期打分（一次算清，日内取最近一期即可） ----
    dates_of: dict[str, list[str]] = {}
    score_of: dict[str, list[float]] = {}
    latest: dict[str, dict] = {}
    dist_latest: Counter = Counter()
    dist_rec: Counter = Counter()
    fill_acc: dict[str, float] = {c: 0.0 for c in pos}
    n_rec_total = 0
    basis_cnt = Counter()
    failed: list[str] = []

    for code in codes:
        try:
            recs = _dedup_date(rows_all[code])
            if not recs:
                continue
            ds = [r[0] for r in recs]
            npa = np_map.get(code) or {}
            sc, keep = [], None
            for i, (ann, vals) in enumerate(recs):
                pi = _yoy_prev(ds, i)
                prev = recs[pi][1] if pi is not None else None
                s, det = _score(vals, prev, pos, npa, ann, recs[pi][0] if pi is not None else None)
                sc.append(s)
                dist_rec[_bucket(s)] += 1
                basis_cnt["yoy" if pi is not None else "none"] += 1
                for c, j in pos.items():
                    fill_acc[c] += 1.0 if (j < len(vals) and _num(vals[j]) is not None) else 0.0
                n_rec_total += 1
                keep = {"code": code, "ann_date": ann, "score": round(s, 2),
                        "items": {k: det[k] for k in ITEMS}}
            dates_of[code] = ds
            score_of[code] = sc
            if keep is not None:
                latest[code] = keep
                dist_latest[_bucket(keep["score"])] += 1
        except Exception as e:  # noqa: BLE001
            print(f"[uq] {code} 打分失败（{type(e).__name__}: {e}）", file=sys.stderr)
            failed.append(code)

    if not score_of:
        print("[uq] 无任何有效打分", file=sys.stderr)
        return 3

    # ---- 每日通过率（>=PASS_SCORE 占比） ----
    try:
        cal = list((_load(PE_FILE, "pe_panel").get("dates") or []))
    except FileNotFoundError:
        cal = sorted({d for ds in dates_of.values() for d in ds})
        print("[uq] 无 pe_panel：交易日退化用公告日并集", file=sys.stderr)
    if a.max_days > 0:
        cal = cal[-a.max_days:]

    # ---- 导出逐日分数（供主模型做质量过滤） ----
    try:
        _panel = {}
        for _code in score_of:
            _ds, _sc = dates_of[_code], score_of[_code]
            _row = {}
            for _day in cal:
                _j = bisect_right(_ds, _day) - 1
                if _j >= 0:
                    _row[_day] = float(_sc[_j])
            _panel[_code] = _row
        import pickle as _pk
        with open(OUT_DEFAULT.parent / "quality_scores.pkl", "wb") as _f:
            _pk.dump(_panel, _f, protocol=4)
        print(f"[uq] 逐日分数 {len(_panel)} 只 → quality_scores.pkl", flush=True)
    except Exception as _e:  # noqa: BLE001
        print(f"[uq] 逐日分数导出失败：{_e}", file=sys.stderr)


    daily = []
    if not a.skip_daily:
        for day in cal:
            n = ok = 0
            for code, ds in dates_of.items():
                j = bisect_right(ds, day) - 1
                if j < 0:
                    continue
                n += 1
                if score_of[code][j] >= PASS_SCORE:
                    ok += 1
            if n >= MIN_UNIVERSE:
                daily.append({"date": day, "scored": n, "passed": ok,
                              "pass_rate": round(ok / n, 4)})

    rates = [d["pass_rate"] for d in daily]
    max_n = max((d["scored"] for d in daily), default=0)
    mature = [d["pass_rate"] for d in daily if d["scored"] >= 0.9 * max_n] if max_n else []
    daily_summary = {
        "days": len(daily),
        "universe_mean": round(sum(d["scored"] for d in daily) / len(daily), 1) if daily else 0.0,
        "pass_rate_mean": round(sum(rates) / len(rates), 4) if rates else None,
        "pass_rate_min": round(min(rates), 4) if rates else None,
        "pass_rate_max": round(max(rates), 4) if rates else None,
        # 覆盖成熟期（打分股票数 >= 90% 峰值）的同口径统计，剔除覆盖爬坡期
        "mature_days": len(mature),
        "pass_rate_mean_mature": round(sum(mature) / len(mature), 4) if mature else None,
        "pass_rate_min_mature": round(min(mature), 4) if mature else None,
        "first_day": daily[0] if daily else None,
        "last_day": daily[-1] if daily else None,
    }

    fill = {c: round(v / n_rec_total, 4) for c, v in fill_acc.items()} if n_rec_total else {}
    out = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": {"panel": FINA_FILE.relative_to(ROOT).as_posix(),
                   "panel_fetched_at": panel.get("fetched_at"),
                   "aux": FIN_FILE.relative_to(ROOT).as_posix() if np_map else None},
        "spec": {"items": [ITEM_DESC[k] for k in ITEMS], "pass_score": PASS_SCORE,
                 "yoy_window_days": [YOY_MIN, YOY_MAX], "issue_tol": ISSUE_TOL,
                 "neutral_missing": NEUTRAL, "min_universe_per_day": MIN_UNIVERSE,
                 "pit": "ann_date <= day，取最近一期；同比只用更早记录"},
        "pit_audit": _pit_audit(dates_of, cal),
        "coverage": {
            "panel_codes": len(rows_all),
            "scored_codes": len(score_of),
            "codes_with_latest": len(latest),
            "records_scored": n_rec_total,
            "failed_codes": len(failed),
            "yoy_pair_share": round(basis_cnt["yoy"] / n_rec_total, 4) if n_rec_total else None,
        },
        "field_fill": fill,
        "score_distribution_latest": {str(i): dist_latest.get(i, 0) for i in range(10)},
        "score_distribution_records": {str(i): dist_rec.get(i, 0) for i in range(10)},
        "daily_pass_rate": daily_summary,
        "samples": sorted(latest.values(), key=lambda x: (-x["score"], x["code"]))[:5]
                   if len(latest) <= 5 else _sample_5(latest),
    }

    outp = Path(a.out)
    outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[uq] 打分 {len(score_of)} 只 / {n_rec_total} 期；"
          f"均值 {sum(score_of[c][-1] for c in score_of) / len(score_of):.2f}；"
          f"每日通过率 {daily_summary['pass_rate_mean']} → {outp}", file=sys.stderr)
    return 0


def _pit_audit(dates_of: dict[str, list[str]], cal: list[str], n: int = 200) -> dict:
    """抽样校验 PIT：每个 (股票, 交易日) 取到的记录应满足 ann_date <= day < 下一条 ann_date。"""
    codes = sorted(dates_of)
    if not codes or not cal:
        return {"checked": 0, "violations": 0, "rule": "ann_date <= day < next ann_date"}
    days = cal[:: max(1, len(cal) // 40)][:40]
    pick = codes[:: max(1, len(codes) // 5)][:5]
    checked = bad = 0
    for day in days:
        for c in pick:
            ds = dates_of[c]
            j = bisect_right(ds, day) - 1
            if j < 0:
                continue
            checked += 1
            nxt = ds[j + 1] if j + 1 < len(ds) else None
            if ds[j] > day or (nxt is not None and nxt <= day):
                bad += 1
    return {"checked": checked, "violations": bad,
            "rule": "ann_date <= day < next ann_date"}


def _sample_5(latest: dict) -> list[dict]:
    """样例 5 只：按分数分位取（高/中高/中/中低/低），覆盖分布。"""
    ordered = sorted(latest.values(), key=lambda x: (-x["score"], x["code"]))
    if len(ordered) <= 5:
        return ordered
    n = len(ordered)
    picks = [ordered[int(n * q)] for q in (0.0, 0.25, 0.5, 0.75, 0.999)]
    seen, out = set(), []
    for p in picks:
        if p["code"] not in seen:
            seen.add(p["code"])
            out.append(p)
    return out


if __name__ == "__main__":
    sys.exit(main())
