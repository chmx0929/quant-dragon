#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全市场成交量预估：实时累计成交额 → 折算全天 → 与近 20 日均量比较。

用途：盘中判断「今天是缩量还是放量」。缩量 + 上午冲高，下午走弱概率大；
放量则趋势更可能延续。供 09:00/10:00/11:00 之后的买卖决策参考。

用法：python scripts/market_volume.py [--json]
输出：reports/market_volume.json
"""
from __future__ import annotations
import json, pickle, sys
from datetime import datetime
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from datahub.realtime import fetch_quotes  # noqa: E402

OUT = ROOT / "reports" / "market_volume.json"

# 各时点累计成交额占全天比例（A 股典型 U 形分布；10:00 来自本地 5 分钟数据实测 30.3%）
SHARE = {
    "09:45": 0.18, "10:00": 0.30, "10:30": 0.38, "11:00": 0.46, "11:30": 0.54,
    "13:00": 0.58, "13:30": 0.70, "14:00": 0.80, "14:30": 0.88, "14:55": 0.97, "15:00": 1.00,
}


def _share_now(hhmm: str) -> float:
    keys = sorted(SHARE)
    if hhmm <= keys[0]:
        return SHARE[keys[0]]
    for k in keys:
        if hhmm <= k:
            prev = keys[keys.index(k) - 1] if keys.index(k) > 0 else k
            span = (datetime.strptime(k, "%H:%M") - datetime.strptime(prev, "%H:%M")).seconds
            if span <= 0:
                return SHARE[k]
            used = (datetime.strptime(hhmm, "%H:%M") - datetime.strptime(prev, "%H:%M")).seconds
            w = max(0.0, min(1.0, used / span))
            return SHARE[prev] + (SHARE[k] - SHARE[prev]) * w
    return 1.0


def main() -> int:
    now = datetime.now()
    hhmm = now.strftime("%H:%M")
    q, _ = fetch_quotes(["000001.SH", "399001.SZ"])
    amt_wan = 0.0
    for c in ("000001.SH", "399001.SZ"):
        v = q.get(c) or {}
        try:
            amt_wan += float(v.get("amount_wan") or 0)
        except (TypeError, ValueError) as exc:
            print(f"[warn] {c} 成交额无法解析：{exc}", file=sys.stderr)
    if amt_wan <= 0:
        print("行情缺失，无法统计", file=sys.stderr)
        return 2
    today_amt_yi = amt_wan / 1e4                      # 万元 → 亿元
    files = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))
    hist = []
    if files:
        mkt = pickle.loads(files[-1].read_bytes())
        for d in sorted(str(k) for k in mkt)[-21:-1]:
            row = mkt.get(d) or {}
            s = sum(float(v.get("amount") or 0) for v in row.values())
            if s > 0:
                hist.append(s / 1e5)                  # 千元 → 亿元
    avg20 = float(np.mean(hist)) if hist else np.nan
    share = _share_now(hhmm)
    proj = today_amt_yi / share if share > 0 else np.nan
    ratio = proj / avg20 if (np.isfinite(avg20) and avg20 > 0) else np.nan
    if not np.isfinite(ratio):
        verdict, tip = "未知", "缺少历史成交额"
    elif ratio < 0.8:
        verdict, tip = "显著缩量", "下午低走概率大：不追买，持仓可考虑上午减"
    elif ratio < 0.95:
        verdict, tip = "小幅缩量", "谨慎开仓，等尾盘确认"
    elif ratio <= 1.2:
        verdict, tip = "量能正常", "按规则执行"
    else:
        verdict, tip = "放量", "趋势更易延续，可正常参与"
    res = {
        "time": now.strftime("%Y-%m-%d %H:%M"),
        "today_amt_yi": round(today_amt_yi, 1),
        "avg20_amt_yi": round(avg20, 1) if np.isfinite(avg20) else None,
        "progress": round(share * 100, 1),
        "projected_amt_yi": round(proj, 1) if np.isfinite(proj) else None,
        "ratio_vs_avg20": round(ratio, 2) if np.isfinite(ratio) else None,
        "verdict": verdict,
        "tip": tip,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== 全市场量能 {res['time']} ===")
    print(f"当前累计 {res['today_amt_yi']} 亿（时间进度 {res['progress']}%）")
    if res["avg20_amt_yi"]:
        print(f"折算全天 {res['projected_amt_yi']} 亿 vs 20日均量 {res['avg20_amt_yi']} 亿 → {res['ratio_vs_avg20']}x")
    print(f"判定：{verdict}｜{tip}")
    # 量能算完后立刻回写「盘中监控」（否则表里显示的是上一轮的旧值）
    import subprocess as _sp
    try:
        _sp.run([sys.executable, str(ROOT / "scripts" / "feishu_intraday_sync.py")], cwd=ROOT, timeout=120)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 盘中监控写表失败：{_e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
