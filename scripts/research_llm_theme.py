#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""LLM 题材层选股：让大模型从当日新闻判断题材强弱（2026-11-26）。

背景：个股级 LLM 重排做过全样本验证（446 天），增量只有 +0.087pp、t=0.55，无效。
用户要求继续推进，改做**题材层**判断——新闻的信息密度在题材层更高。

做法（每个交易日 T）：
  1. 取当日 walk-forward 候选里出现的题材（含候选数、最高模型分）；
  2. 取当日新闻标题（前 16 条）；
  3. LLM 输出「未来 3 个交易日最强的题材」；
  4. 在该题材内取模型分最高的股票，T+1 开盘买、T+3 开盘卖；
  5. 与「模型 top1」逐日配对比较。

输入：data/backtest/wf_signals_ridge.json、data/news/news_<date>.jsonl
输出：data/backtest/llm_theme_eval.json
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
OUT = ROOT / "data" / "backtest" / "llm_theme_eval.json"
COST = 0.0026


def headlines(day: str, max_n: int = 16):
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


def theme_ctx(cands):
    """{题材: {"n": 候选数, "best": 最高分}}"""
    out = {}
    for c in cands:
        th = str(c.get("theme") or "").strip()
        if not th:
            continue
        d = out.setdefault(th, {"n": 0, "best": -9e9})
        d["n"] += 1
        d["best"] = max(d["best"], float(c.get("score") or -9e9))
    return out


def prompt_for(day, themes, heads):
    tl = sorted(themes.items(), key=lambda kv: -kv[1]["best"])
    rows = ["- %s（候选 %d 只，最高分 %+.3f）" % (k, v["n"], v["best"]) for k, v in tl]
    news = "\n".join("- " + h for h in heads) if heads else "(无新闻样本)"
    fmt = '{"theme":"题材名"}'
    return ("你是A股短线题材专家。下面是 %s 收盘后的候选题材（来自涨停梯队/舆情发现的题材池）"
            "与当日新闻标题。请判断未来 3 个交易日哪个题材最可能被资金追捧，只输出 JSON：%s"
            "（必须从给出的题材名里选一个）。\n\n候选题材：\n%s\n\n当日新闻：\n%s"
            % (day, fmt, "\n".join(rows), news))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=3, help="每 N 天取一天")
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

    res = []
    for n, day in enumerate(days, 1):
        if day not in idx or idx[day] + 3 >= len(all_days):
            continue
        cands = d[day][:10]
        themes = theme_ctx(cands)
        if len(themes) < 2:
            continue
        msg = prompt_for(day, themes, headlines(day))
        try:
            raw = _post([{"role": "user", "content": msg}], key=key, timeout=90)
        except Exception as e:  # noqa: BLE001
            print("[llm_theme] %s failed %s" % (day, type(e).__name__), file=sys.stderr)
            continue
        m = re.search(r"\{[\s\S]*\}", raw or "")
        theme = ""
        if m:
            try:
                theme = str(json.loads(m.group(0)).get("theme") or "").strip()
            except ValueError:
                theme = ""
        if theme not in themes:
            continue

        in_theme = [c for c in cands if str(c.get("theme") or "").strip() == theme]
        code_llm = max(in_theme, key=lambda c: float(c.get("score") or -9e9))["code"]
        code_model = cands[0]["code"]

        def ret(code):
            b = (mkt.get(all_days[idx[day] + 1]) or {}).get(code) or {}
            x = (mkt.get(all_days[idx[day] + 3]) or {}).get(code) or {}
            try:
                return float(x["open"]) / float(b["open"]) - 1 - COST
            except (KeyError, TypeError, ValueError):
                return None

        r_llm, r_model = ret(code_llm), ret(code_model)
        if r_llm is None or r_model is None:
            continue
        res.append({"day": day, "theme": theme, "llm": code_llm, "model": code_model,
                    "r_llm": round(r_llm, 5), "r_model": round(r_model, 5)})
        if n % 10 == 0:
            print("  %d/%d" % (n, len(days)), flush=True)

    if not res:
        print("no samples", file=sys.stderr)
        return 3
    rl = [x["r_llm"] for x in res]
    rm = [x["r_model"] for x in res]
    diffs = [a1 - b1 for a1, b1 in zip(rl, rm)]
    n = len(diffs)
    mean = sum(diffs) / n
    sd = (sum((x - mean) ** 2 for x in diffs) / (n - 1)) ** 0.5
    t = mean / (sd / n ** 0.5) if sd else 0.0
    by = {}
    for x in res:
        by.setdefault(x["day"][:4], []).append(x["r_llm"] - x["r_model"])
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "n": n,
           "llm_mean_pct": round(100 * st.mean(rl), 3),
           "llm_win_pct": round(100 * sum(1 for r in rl if r > 0) / n, 1),
           "model_mean_pct": round(100 * st.mean(rm), 3),
           "model_win_pct": round(100 * sum(1 for r in rm if r > 0) / n, 1),
           "diff_pp": round(100 * mean, 3), "t": round(t, 2),
           "same_pick_pct": round(100 * sum(1 for x in res if x["llm"] == x["model"]) / n, 1),
           "by_year_diff_pp": {y: round(100 * st.mean(v), 3) for y, v in sorted(by.items())},
           "samples": res}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("LLM theme-pick: mean %+.3f%% win %.1f%%" % (out["llm_mean_pct"], out["llm_win_pct"]))
    print("model top1   : mean %+.3f%% win %.1f%%" % (out["model_mean_pct"], out["model_win_pct"]))
    print("diff %+.3fpp  t=%.2f  same %.1f%%  n=%d" % (out["diff_pp"], out["t"], out["same_pick_pct"], n))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
