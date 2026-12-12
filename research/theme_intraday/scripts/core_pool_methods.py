"""事后事件研究。以同一主板非 ST 成员基准比较历史核心池，不是交易回测。"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import fmean

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from engine.v7_universe import eligible
from research.theme_intraday.scripts.build_core_history_full import OUTPUT, Market, load


def pools(history):
    counts = Counter(code for wave in history for code in wave)
    repeat = {code for code, n in counts.items() if n >= 2}
    score = defaultdict(float)
    for age, wave in enumerate(reversed(history)):
        for code in wave:
            score[code] += 0.5**age
    return {
        "all_prior": set(counts),
        "latest": history[-1],
        "last2": history[-1] | history[-2],
        "repeat2": repeat,
        "latest_plus_repeat": history[-1] | repeat,
        "decay": set(sorted(score, key=lambda c: (-score[c], c))[:4]),
    }


def compare(market, members, history):
    """仅按指数代码分组。起点当天收盘已明确的上一段才参与，当前段仍含事后选择。"""
    groups = defaultdict(list)
    for wave in history:
        if wave["confirmed"]:
            groups[wave["code"]].append(wave)
    outcomes = defaultdict(list)
    for index, waves in groups.items():
        for current in sorted(waves, key=lambda x: x["start"]):
            s, e = current["start"], current["peak"]
            prior = [
                {r["code"] for r in w["cores"]}
                for w in sorted(waves, key=lambda x: x["confirmed"])
                if w["confirmed"] <= s
            ]
            if not prior:
                continue
            returns = {}
            for code in members[index]:
                if not eligible(market.master, code, s) or not eligible(market.master, code, e):
                    continue
                base, end = market.adjusted(code, s), market.adjusted(code, e)
                if base and end:
                    returns[code] = end / base - 1
            if not returns:
                continue
            candidates = {"prior_1plus": set.union(*prior)}
            if len(prior) >= 2:
                candidates.update(pools(prior))
            benchmark = fmean(returns.values())
            for method, codes in candidates.items():
                valid = sorted(codes & returns.keys())
                if valid:
                    outcomes[method].append((fmean(returns[c] for c in valid), benchmark))
    return {
        key: {
            "n": len(values),
            "core": round(100 * fmean(a for a, b in values), 3),
            "all": round(100 * fmean(b for a, b in values), 3),
            "excess_pp": round(100 * fmean(a - b for a, b in values), 3),
            "outperform_pct": round(100 * fmean(a > b for a, b in values), 2),
        }
        for key, values in outcomes.items()
    }


if __name__ == "__main__":
    if not OUTPUT.exists():
        raise SystemExit("请先运行 build_core_history_full.py")
    history = json.loads(OUTPUT.read_bytes())
    market = Market()
    if history["through"] != market.days[-1]:
        raise SystemExit("日期不一致，请重建核心库")
    output = {
        "through": history["through"],
        "membership": "static",
        "results": compare(market, load("ths/ths_member.pkl"), history["rows"]),
    }
    text = json.dumps(output, ensure_ascii=False, indent=1)
    print(text)
    Path(__file__).resolve().parents[1].joinpath("core_pool_corrected.json").write_text(
        text + "\n", encoding="utf-8"
    )
