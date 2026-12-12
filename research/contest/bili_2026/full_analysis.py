"""核对两位 UP 主的转录覆盖。只对 UP A 的公开【观察】标题按转录词频差分组。
默认改写本地 full_analysis.json，--dry-run 仅打印结果。不调用转写或分类服务。"""

import argparse
import json
from pathlib import Path
from statistics import mean
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from research.contest.bili_2026.upA_title_backtest import AUTHORS, K, backtest
from scripts.blogger_common import load_pickle

BULL = ["看多", "反弹", "机会", "底部", "上攻", "看好", "布局", "加仓", "低吸", "修复"]
BEAR = ["出货", "诱多", "风险", "下跌", "减仓", "清仓", "不碰", "谨慎", "套人", "见顶"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    meta = {}
    for uid in AUTHORS.values():
        videos = json.loads((K / f"meta_{uid}.json").read_text(encoding="utf-8"))
        for video in videos:
            meta[video["bvid"]] = video
    texts = {}
    for path in (K / "transcripts").glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("bvid") in meta and (data.get("transcript") or "").strip():
            texts[data["bvid"]] = data["transcript"]
    result = {"transcripts": len(texts), "chars": sum(map(len, texts.values()))}
    print(result)
    for label, uid in AUTHORS.items():
        print(label, sum(meta[b]["uid"] == uid for b in texts))
    for word in ("首板", "倍量", "试盘", "集合竞价", "诱多", "出货", "止损", "仓位"):
        print(word, sum(word in text for text in texts.values()))

    videos = [meta[b] for b in texts if meta[b]["uid"] == AUTHORS["A"]]
    report = backtest(
        videos,
        load_pickle("data/backtest/cache/marketx_live.pkl"),
        load_pickle("data/alt/v7_security_master.pkl"),
    )
    rows = report["rows"]
    for row in rows:
        text = texts[row["bvid"]]
        row["sent"] = sum(text.count(k) for k in BULL) - sum(text.count(k) for k in BEAR)
        row["title"] = meta[row["bvid"]]["title"][:120]
    for label, predicate in [
        ("ALL", lambda x: True),
        ("BULL", lambda x: x > 0),
        ("BEAR", lambda x: x < 0),
        ("NEUTRAL", lambda x: x == 0),
    ]:
        values = [row["ret"] for row in rows if predicate(row["sent"])]
        if values:
            print(
                label,
                len(values),
                "win",
                round(mean(v > 0 for v in values) * 100, 1),
                "mean",
                round(mean(values), 2),
            )
    if not args.dry_run:
        result["A_obs"] = rows
        (K / "full_analysis.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
        )


if __name__ == "__main__":
    main()
