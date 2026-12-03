# -*- coding: utf-8 -*-
"""细粒度概念监控（仅展示，不参与选股）。

覆盖 DeepSeek概念 / 华为昇腾 等热概念指数，输出今日涨幅、5日强度、是否站上 MA7。
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))

WANT = ["DeepSeek概念", "华为昇腾", "华为鲲鹏", "华为海思概念股", "华为欧拉", "华为汽车", "华为概念",
        "共封装光学(CPO)", "存储芯片", "MLCC概念", "AI PC", "AI视频", "AI语料", "AIGC概念", "中国AI 50",
        "算力租赁", "东数西算(算力)", "数据要素", "云计算", "大数据", "网络安全", "信创",
        "机器人概念", "人形机器人", "减速器", "PEEK材料", "固态电池", "低空经济", "商业航天",
        "光刻胶", "第三代半导体", "先进封装", "光纤概念", "6G概念", "卫星导航",
        "创新药", "减肥药", "脑机接口", "合成生物", "军工信息化", "军工电子", "可控核聚变"]


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    idx = pro.ths_index()
    name2code = {}
    for _, r in idx.iterrows():
        n = str(r["name"])
        if n not in name2code:
            name2code[n] = str(r["ts_code"])
    rows = []
    for nm in WANT:
        code = name2code.get(nm)
        if not code:
            print(f"[warn] 找不到概念指数：{nm}", file=sys.stderr)
            continue
        try:
            df = pro.ths_daily(ts_code=code, start_date="20260801", end_date="20261202")
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] {nm} 拉取失败：{exc}", file=sys.stderr)
            continue
        if df is None or len(df) < 8:
            continue
        df = df.sort_values("trade_date")
        cl = df["close"].astype(float).values
        pct = df["pct_change"].astype(float).values if "pct_change" in df.columns else np.zeros(len(df))
        ma7 = float(np.mean(cl[-7:]))
        s5 = float(cl[-1] / cl[-6] - 1) * 100 if len(cl) >= 6 else float("nan")
        rows.append({"concept": nm, "code": code, "date": str(df["trade_date"].iloc[-1]),
                     "pct": round(float(pct[-1]), 2), "s5": round(s5, 2),
                     "above_ma7": bool(cl[-1] > ma7)})
    rows.sort(key=lambda r: -r["s5"])
    out = ROOT / "reports" / "concept_watch.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== 细粒度概念强弱（{rows[0]['date'] if rows else '-'}，共{len(rows)}个，仅监控）===")
    for r in rows:
        flag = "站上MA7" if r["above_ma7"] else "跌破MA7"
        print(f'  {r["concept"]:<14} 今日 {r["pct"]:+.2f}%  5日 {r["s5"]:+.2f}%  {flag}')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())