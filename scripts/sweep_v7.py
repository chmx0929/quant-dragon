#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 参数批量寻优器（顺序跑、可续跑、每个变体单独落盘）。

为什么不是「网格搜索框架」
--------------------------
116 笔样本上做几十维全量网格 = 过拟合（项目已多次踩过）。本脚本只做**受控实验**：
每一组变体只动 1~2 个参数，结果逐行落进 JSON，跑完再判「是否采纳」。

判定纪律（写在报告里，不靠记忆）
------------------------------
采纳一条参数必须同时满足：① 累计收益高于现行；② 分年至少 3/5 段不变差；
③ 单笔中位不变差；④ 差异笔数 ≥ 5（否则视为噪声）。只满足「累计更高」一律不采纳。

用法
----
    E:/anaconda3/python.exe scripts/sweep_v7.py --group buy      # 买点主参数
    E:/anaconda3/python.exe scripts/sweep_v7.py --group grid     # 涨幅×量比 2D
    E:/anaconda3/python.exe scripts/sweep_v7.py --group gate     # 行业门槛/换手
    E:/anaconda3/python.exe scripts/sweep_v7.py --group amt      # 成交额口径
    ... --dry-run 只打印命令
续跑：同一个 `--out` 里已存在的变体会被跳过（改 tag 就是新一批）。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PY = r"E:/anaconda3/python.exe"
CACHE = ROOT / "data" / "backtest" / "cache" / "marketx_20220104_20261204.pkl"
DEFAULT_END = "20261204"

# 变体定义：id / 说明 / 覆盖参数（键名与 argparse 一致，用下划线）
GROUPS: dict[str, list[dict]] = {
    "buy": [
        {"id": "pct_b_5", "desc": "涨幅门槛 6%→5%", "args": {"pct_b": 5}},
        {"id": "pct_b_7", "desc": "涨幅门槛 6%→7%", "args": {"pct_b": 7}},
        {"id": "pct_b_8", "desc": "涨幅门槛 6%→8%", "args": {"pct_b": 8}},
        {"id": "vol_b_1.1", "desc": "量比 1.2→1.1", "args": {"vol_b": 1.1}},
        {"id": "vol_b_1.4", "desc": "量比 1.2→1.4", "args": {"vol_b": 1.4}},
        {"id": "vol_b_1.6", "desc": "量比 1.2→1.6", "args": {"vol_b": 1.6}},
    ],
    "grid": [
        {"id": "g_p5_v1.1", "desc": "涨幅5%×量比1.1", "args": {"pct_b": 5, "vol_b": 1.1}},
        {"id": "g_p5_v1.4", "desc": "涨幅5%×量比1.4", "args": {"pct_b": 5, "vol_b": 1.4}},
        {"id": "g_p7_v1.1", "desc": "涨幅7%×量比1.1", "args": {"pct_b": 7, "vol_b": 1.1}},
        {"id": "g_p8_v1.4", "desc": "涨幅8%×量比1.4", "args": {"pct_b": 8, "vol_b": 1.4}},
    ],
    "gate": [
        {"id": "sec_ret5_0", "desc": "行业5日门槛 3%→0%", "args": {"min_sec_ret5": 0}},
        {"id": "sec_ret5_5", "desc": "行业5日门槛 3%→5%", "args": {"min_sec_ret5": 5}},
        {"id": "turn_2.0", "desc": "换手/20日均 上限3→2", "args": {"turn_ratio_max": 2.0}},
        {"id": "turn_4.0", "desc": "换手/20日均 上限3→4", "args": {"turn_ratio_max": 4.0}},
        {"id": "tail30_0.5", "desc": "尾盘过滤 0.95→0.5", "args": {"tail30_max": 0.5}},
        {"id": "tail30_1.5", "desc": "尾盘过滤 0.95→1.5", "args": {"tail30_max": 1.5}},
    ],
    "amt": [
        {"id": "amt_adaptive", "desc": "成交额门槛按市场活跃度自适应", "args": {"min_amt_mode": "adaptive"}},
        {"id": "amt_ratio_1.0", "desc": "成交额 ≥ 自身250日均额×1.0", "args": {"min_amt_mode": "ratio", "min_amt_ratio": 1.0}},
        {"id": "amt_ratio_1.5", "desc": "成交额 ≥ 自身250日均额×1.5", "args": {"min_amt_mode": "ratio", "min_amt_ratio": 1.5}},
    ],
    # ★ 细粒度邻域：主参数的"刀尖"检验（1.2→1.4 掉 400pp，必须知道峰值有多窄）
    "fine": [
        {"id": "pct_b_5.5", "desc": "涨幅门槛 6→5.5", "args": {"pct_b": 5.5}},
        {"id": "pct_b_6.5", "desc": "涨幅门槛 6→6.5", "args": {"pct_b": 6.5}},
        {"id": "vol_b_1.15", "desc": "量比 1.2→1.15", "args": {"vol_b": 1.15}},
        {"id": "vol_b_1.25", "desc": "量比 1.2→1.25", "args": {"vol_b": 1.25}},
        {"id": "vol_b_1.3", "desc": "量比 1.2→1.3", "args": {"vol_b": 1.3}},
    ],
    # ★ 流动性地板（当前最强杠杆：5000万→8000万 累计 +305pp、回撤 −20pp）
    "amt3": [
        {"id": "fixed_6000", "desc": "成交额地板 6000 万", "args": {"min_amt": 6e7}},
        {"id": "fixed_10000", "desc": "成交额地板 1.0 亿", "args": {"min_amt": 1e8}},
        {"id": "fixed_12000", "desc": "成交额地板 1.2 亿", "args": {"min_amt": 1.2e8}},
        {"id": "fixed_15000", "desc": "成交额地板 1.5 亿", "args": {"min_amt": 1.5e8}},
    ],
    # ★ 涨幅峰值宽度（6.0→6.5 是 +93pp，必须确认是平台还是尖峰）
    "grid2": [
        {"id": "pct_b_6.25", "desc": "涨幅门槛 6.25", "args": {"pct_b": 6.25}},
        {"id": "pct_b_6.75", "desc": "涨幅门槛 6.75", "args": {"pct_b": 6.75}},
        {"id": "p6.5_amt8000", "desc": "涨幅6.5 + 地板8000万", "args": {"pct_b": 6.5, "min_amt": 8e7}},
        {"id": "p6.0_amt10000", "desc": "涨幅6.0 + 地板1.0亿", "args": {"min_amt": 1e8}},
    ],
    # ★ P1-4 安慰剂：当日合格候选里**随机取一只**（过滤不变，只随机"选谁"）。
    #   目的：检验排序键（板块强度 + 板内取最弱）是否真有 alpha。
    "seed": [{"id": f"seed_{k}", "desc": f"随机选股 seed={k}", "args": {"rank": "random", "seed": k}}
             for k in range(1, 11)],
    # 卖点侧阈值（新基准上尚未扫过；旧文档的 pp 差全部作废）
    # 板块跌幅阈值的左邻域（−2.0 是最优，需确认平台宽度）
    # 「收益优先」组合档：市值不限 + 板块跌幅 −2.0（两项单独都有 +，需看叠加）
    "combo": [
        {"id": "aggr_mvoff_drop20", "desc": "市值不限 + 板块跌幅 −2.0",
         "args": {"mv_mode": "off", "exit_sec_drop": -2.0}},
    ],
    "exit2": [
        {"id": "sec_drop_-1.5", "desc": "板块跌幅阈值 −1.5%", "args": {"exit_sec_drop": -1.5}},
        {"id": "sec_drop_-1.0", "desc": "板块跌幅阈值 −1.0%", "args": {"exit_sec_drop": -1.0}},
    ],
    "exit": [
        {"id": "sec_drop_-2.0", "desc": "板块跌幅阈值 −2.0%", "args": {"exit_sec_drop": -2.0}},
        {"id": "sec_drop_-3.0", "desc": "板块跌幅阈值 −3.0%", "args": {"exit_sec_drop": -3.0}},
        {"id": "sec_drop_-3.5", "desc": "板块跌幅阈值 −3.5%", "args": {"exit_sec_drop": -3.5}},
        {"id": "sec_weak_1", "desc": "板块连弱 1 日即卖", "args": {"sec_weak_days": 1}},
        {"id": "sec_weak_3", "desc": "板块连弱 3 日才卖", "args": {"sec_weak_days": 3}},
        {"id": "dump_1.2", "desc": "放量倍数 1.5→1.2", "args": {"dump_vol_mult": 1.2}},
        {"id": "dump_2.0", "desc": "放量倍数 1.5→2.0", "args": {"dump_vol_mult": 2.0}},
    ],
    # 市值上限（用户「多赚」口径下，放开大市值可能增加机会）
    "mv": [
        {"id": "mv_500", "desc": "市值上限 500 亿", "args": {"max_mv": 500}},
        {"id": "mv_1500", "desc": "市值上限 1500 亿", "args": {"max_mv": 1500}},
        {"id": "mv_off", "desc": "市值不限（--mv-mode off）", "args": {"mv_mode": "off"}},
    ],
    "amt2": [
        {"id": "fixed_3000", "desc": "对照：固定 3000 万", "args": {"min_amt": 3e7}},
        {"id": "adapt_3000", "desc": "自适应（基准 3000 万）", "args": {"min_amt": 3e7, "min_amt_mode": "adaptive"}},
        {"id": "fixed_8000", "desc": "对照：固定 8000 万", "args": {"min_amt": 8e7}},
        {"id": "adapt_8000", "desc": "自适应（基准 8000 万）", "args": {"min_amt": 8e7, "min_amt_mode": "adaptive"}},
    ],
    "hold": [
        {"id": "sent_hold_92", "desc": "情绪抑制 95→92", "args": {"sent_hold": 92}},
        {"id": "sent_hold_97", "desc": "情绪抑制 95→97", "args": {"sent_hold": 97}},
        {"id": "sent_buy_25", "desc": "情绪买入 35→25", "args": {"sent_min": 25}},
        {"id": "sent_buy_40", "desc": "情绪买入 35→40", "args": {"sent_min": 40}},
    ],
}


def _cmd(overrides: dict, out: Path, end: str, cache: Path) -> str:
    from config import v7 as V7
    base = V7.as_command(str(cache), str(out), end)
    extra = " ".join(f"--{k.replace('_', '-')} {v}" for k, v in overrides.items())
    return f"{base} {extra}"


def _summary(res: dict) -> dict:
    import numpy as np
    rets = np.array([t["ret"] for t in res.get("trades") or []]) / 100.0
    if len(rets) == 0:
        return {"n": 0}
    top5 = float(np.sort(rets)[-5:].sum() / rets.sum() * 100) if rets.sum() else None
    return {
        "n": res.get("n"), "win": res.get("win"),
        "mean": res.get("mean"), "median": round(float(np.median(rets)) * 100, 3),
        "cum": res.get("cum"), "mdd": res.get("mdd"),
        "net_cum": res.get("net_cum"), "net_cagr": res.get("net_cagr"),
        "t": round(float(rets.mean() / (rets.std(ddof=1) / len(rets) ** 0.5)), 2),
        "top5_share": round(top5, 1) if top5 is not None else None,
        "by_year": {y: v.get("ret_pct") for y, v in (res.get("by_year") or {}).items()},
        "exits": res.get("exits"),
        "excl_top10": round(float((np.prod(1 + np.sort(rets)[:-10]) - 1) * 100), 1),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", required=True, choices=sorted(GROUPS))
    ap.add_argument("--tag", default="")
    ap.add_argument("--end", default=DEFAULT_END)
    ap.add_argument("--cache", default=str(CACHE))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    tag = a.tag or a.group
    out_json = ROOT / "reports" / f"v7_sweep_{tag}.json"
    done = json.loads(out_json.read_text(encoding="utf-8")) if out_json.exists() else {}
    cache = Path(a.cache)

    for v in GROUPS[a.group]:
        vid = v["id"]
        out_v = ROOT / "reports" / "_sweep_tmp" / f"{tag}_{vid}.json"
        if vid in done and (done[vid] or {}).get("cum") is not None:
            print(f"[skip] {vid} 已有结果", flush=True)
            continue
        cmd = _cmd(v["args"], out_v, a.end, cache)
        print(f"\n[run] {vid}  {v['desc']}\n      {cmd}", flush=True)
        if a.dry_run:
            continue
        out_v.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(cmd, shell=True, cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode != 0 or not out_v.exists():
            print(f"[fail] {vid} rc={r.returncode}\n{(r.stderr or '')[-800:]}", file=sys.stderr)
            done[vid] = {"id": vid, "desc": v["desc"], "args": v["args"], "error": (r.stderr or "")[-400:]}
        else:
            res = json.loads(out_v.read_text(encoding="utf-8"))
            done[vid] = {"id": vid, "desc": v["desc"], "args": v["args"], **_summary(res)}
            print(f"[ok] {vid}: n={done[vid]['n']} cum={done[vid]['cum']} "
                  f"mdd={done[vid]['mdd']} median={done[vid]['median']}", flush=True)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")

    if not a.dry_run:
        print("\n==== 结果 ====", flush=True)
        hdr = f"{'变体':16s}{'笔数':>5s}{'累计%':>10s}{'回撤%':>9s}{'中位%':>8s}{'胜率%':>8s}{'t':>6s}"
        print(hdr)
        for vid, d in done.items():
            if d.get("error"):
                print(f"{vid:16s}  ERROR")
                continue
            print(f"{vid:16s}{d['n']:>5}{d['cum']:>10.1f}{d['mdd']:>9.2f}"
                  f"{d['median']:>8.2f}{d['win']:>8.1f}{d['t']:>6.2f}")
        print(f"\n→ {out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
