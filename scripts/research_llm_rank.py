#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 选股增强：在模型 top-N 候选里用大模型重排（2026-11-26）。

背景：walk-forward 实测生产 Ridge 的 top1 在 2026 年是负的（均笔 -0.28%/笔），
用户要求「借大模型的力量提升选股」。本脚本做最小可行实验：
  同一天的 top-N 候选中，让 LLM 结合当日新闻重排，比较「LLM 第一」与「模型第一」的 3 日收益。

输入：data/backtest/wf_signals_ridge.json（walk-forward 真实打分）
      data/news/news_<date>.jsonl（当日新闻）
输出：data/backtest/llm_rank_eval.json
"""
from __future__ import annotations

import argparse
import json
import pickle
import re
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
SIG = ROOT / "data" / "backtest" / "wf_signals_ridge.json"
NEWS = ROOT / "data" / "news"
OUT = ROOT / "data" / "backtest" / "llm_rank_eval.json"
COST = 0.0026
TOPK = 6


def news_headlines(day: str, max_n: int = 14):
    iso = day[:4] + "-" + day[4:6] + "-" + day[6:]
    p = NEWS / ("news_" + iso + ".jsonl")
    if not p.exists():
        return []
    out, seen = [], set()
    try:
        with p.open(encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                t = str(r.get("title") or "").strip()
                if len(t) < 8 or t in seen:
                    continue
                seen.add(t)
                out.append(t[:80])
                if len(out) >= max_n:
                    break
    except OSError:
        return []
    return out


def names_map(pro):
    out = {}
    try:
        basic = pro.stock_basic(exchange="", list_status="L", fields="ts_code,name")
        for _, r in basic.iterrows():
            out[str(r["ts_code"])] = str(r["name"])
    except Exception as e:  # noqa: BLE001
        print("[llm_rank] name map failed", type(e).__name__, file=sys.stderr)
    return out


def prompt_for(day, cands, heads, nm):
    lines = []
    for i, c in enumerate(cands, 1):
        lines.append("%d. %s %s theme:%s model:%+.3f" % (
            i, c["code"], nm.get(c["code"], c["code"]),
            c.get("theme") or "-", float(c["score"])))
    news_txt = "\n".join("- " + h for h in heads) if heads else "(no news)"
    fmt = '{"order":["code1","code2"]}'
    return ("你是A股短线选股专家。下面是 %s 收盘后的候选（代码/名称/题材/模型分）与当日新闻标题。"
            "请判断未来 3 个交易日哪只相对大盘超额收益最高，只输出 JSON：%s"
            "（最重要的放第一位；可以改变模型排序）。\n\n候选：\n%s\n\n新闻：\n%s"
            % (day, fmt, "\n".join(lines), news_txt))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=4, help="每 N 天取一天")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    from datahub.llm_classify import _post, api_key
    key = api_key()
    if not key:
        print("no llm key", file=sys.stderr)
        return 2

    d = json.loads(SIG.read_text(encoding="utf-8"))["days"]
    days = sorted(d)
    if a.sample:
        days = days[::a.sample]
    if a.limit:
        days = days[:a.limit]

    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    all_days = sorted(mkt)
    idx = {x: i for i, x in enumerate(all_days)}

    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    nm = names_map(pro)

    res = []
    for n, day in enumerate(days, 1):
        if day not in idx or idx[day] + 3 >= len(all_days):
            continue
        cands = d[day][:TOPK]
        if len(cands) < 2:
            continue
        msg = prompt_for(day, cands, news_headlines(day), nm)
        try:
            raw = _post([{"role": "user", "content": msg}], key=key, timeout=90)
        except Exception as e:  # noqa: BLE001
            print("[llm_rank] %s failed %s" % (day, type(e).__name__), file=sys.stderr)
            continue
        m = re.search(r"\{[\s\S]*\}", raw or "")
        order = []
        if m:
            try:
                order = [str(x) for x in (json.loads(m.group(0)).get("order") or [])]
            except ValueError:
                order = []
        if not order:
            continue

        def ret(code):
            b = (mkt.get(all_days[idx[day] + 1]) or {}).get(code) or {}
            x = (mkt.get(all_days[idx[day] + 3]) or {}).get(code) or {}
            try:
                return float(x["open"]) / float(b["open"]) - 1 - COST
            except (KeyError, TypeError, ValueError):
                return None

        r_llm, r_model = ret(order[0]), ret(cands[0]["code"])
        if r_llm is None or r_model is None:
            continue
        res.append({"day": day, "llm": order[0], "model": cands[0]["code"],
                    "r_llm": round(r_llm, 5), "r_model": round(r_model, 5)})
        if n % 10 == 0:
            print("  %d/%d" % (n, len(days)), flush=True)

    if not res:
        print("no samples", file=sys.stderr)
        return 3
    rl = [x["r_llm"] for x in res]
    rm = [x["r_model"] for x in res]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "n": len(res), "topk": TOPK,
           "llm_mean_pct": round(100 * st.mean(rl), 3),
           "llm_win_pct": round(100 * sum(1 for r in rl if r > 0) / len(rl), 1),
           "model_mean_pct": round(100 * st.mean(rm), 3),
           "model_win_pct": round(100 * sum(1 for r in rm if r > 0) / len(rm), 1),
           "diff_pp": round(100 * (st.mean(rl) - st.mean(rm)), 3),
           "same_pick_pct": round(100 * sum(1 for x in res if x["llm"] == x["model"]) / len(res), 1),
           "samples": res}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("LLM top1: mean %+.3f%% win %.1f%%" % (out["llm_mean_pct"], out["llm_win_pct"]))
    print("MODEL top1: mean %+.3f%% win %.1f%%" % (out["model_mean_pct"], out["model_win_pct"]))
    print("diff %+.3fpp  same %.1f%%  n=%d" % (out["diff_pp"], out["same_pick_pct"], out["n"]))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
