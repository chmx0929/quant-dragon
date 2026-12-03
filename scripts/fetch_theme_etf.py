#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成精选主题 → 最大 ETF 映射（config/theme_etfs.py 的自动候选）。

对每个主题：在 ETF 名称里按关键词匹配（排除跨境/主动/期货），
按近 40 日成交额取最大的一只；同时找同花顺概念代码（供成分股使用）。
输出：data/etf/theme_etf_candidates.json（人工确认后写入 config/theme_etfs.py）
"""
from __future__ import annotations
import json, re, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "etf" / "theme_etf_candidates.json"

# 主题 → (ETF 名称关键词, 概念名关键词)；概念优先「精确/前缀」匹配
THEMES = {
    "CPO": (["通信设备", "通信"], ["CPO", "共封装"]),
    "光模块": (["通信设备", "通信"], ["光模块", "光通信"]),
    "存储芯片": (["半导体", "芯片"], ["存储芯片", "存储"]),
    "半导体设备": (["半导体材料设备", "半导体"], ["半导体设备", "半导体"]),
    "MLCC": (["消费电子", "电子"], ["MLCC"]),
    "AI PC": (["人工智能", "计算机"], ["AI PC", "AIPC"]),
    "人工智能": (["人工智能"], ["人工智能"]),
    "算力": (["云计算", "大数据"], ["算力", "云计算"]),
    "机器人": (["机器人"], ["机器人"]),
    "新能源车": (["新能源车", "电池"], ["新能源汽车", "锂电池"]),
    "光伏": (["光伏"], ["光伏"]),
    "储能": (["储能"], ["储能"]),
    "军工": (["军工"], ["军工"]),
    "创新药": (["创新药", "医药"], ["创新药"]),
    "中药": (["中药"], ["中药"]),
    "白酒": (["酒ETF", "白酒"], ["白酒"]),
    "银行": (["银行"], ["银行"]),
    "证券": (["证券"], ["证券"]),
    "黄金": (["黄金"], ["黄金"]),
    "煤炭": (["煤炭"], ["煤炭"]),
    "电力": (["电力", "公用事业"], ["电力"]),
}
BAD = ("港股", "港", "恒生", "纳斯达克", "标普", "美国", "日经", "德国", "法国", "非银",
       "科创板", "科创", "QDII", "韩", "中韩", "东南亚", "增强", "主动", "联接", "LOF",
       "期货", "债", "货币", "商品", "短融", "城投", "政金")


def main() -> int:
    from scripts.backtest_ab_tx import _pro
    pro = _pro()
    fb = pro.fund_basic(market="E")
    etfs = [(str(r["ts_code"]), str(r["name"]), str(r.get("list_date") or "")) for _, r in fb.iterrows()]
    idx = pro.ths_index()
    concepts = [(str(r["name"]), str(r["ts_code"])) for _, r in idx.iterrows()]
    out = {}
    for theme, (etf_kws, conc_kws) in THEMES.items():
        kws = etf_kws
        cands = [(c, n) for c, n, ld in etfs
                 if "ETF" in n and not any(b in n for b in BAD)
                 and (not ld or ld <= "20231231")
                 and any(k in n for k in kws)]
        best = None
        for c, n in cands[:10]:
            try:
                df = pro.fund_daily(ts_code=c, start_date="20260920", end_date="20261201")
                time.sleep(0.05)
            except Exception:  # noqa: BLE001
                continue
            if df is None or len(df) < 15:
                continue
            amt = float(df["amount"].astype(float).mean())
            if best is None or amt > best[0]:
                best = (amt, c, n)
        # 概念代码
        conc_code, conc_name, _best = None, None, -1
        for nm, code in concepts:
            for k in conc_kws:
                if nm == k:
                    sc = 3
                elif nm.startswith(k):
                    sc = 2
                elif k in nm:
                    sc = 1
                else:
                    continue
                if sc > _best:
                    _best, conc_code, conc_name = sc, code, nm
                break
        if best:
            out[theme] = {"etf": best[1], "etf_name": best[2], "avg_amt": best[0],
                          "concept": conc_code, "concept_name": conc_name}
            print(f"{theme}: {best[2]}（{best[1]}）| 概念 {conc_name} {conc_code}", flush=True)
        else:
            print(f"{theme}: 未找到 ETF", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[done] {len(out)}/{len(THEMES)} 个主题", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
