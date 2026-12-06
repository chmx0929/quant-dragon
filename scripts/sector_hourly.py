#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""盘中每小时（10:30/11:30/13:30/14:30）：扫描 50 个行业 ETF 的实时强弱。

指标：今日涨幅（实时价/昨收）、5 日强度（近5个交易日复合收益，含实时价）、是否站上 MA7。

输出：reports/sector_hourly.json + 终端摘要
"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from datahub.realtime import fetch_quotes  # noqa: E402

OUT = ROOT / "reports" / "sector_hourly.json"


def main() -> int:
    etf = json.loads("{}")
    import pickle
    etf = pickle.loads((ROOT / "data" / "etf" / "industry_etf.pkl").read_bytes())
    codes = [v["code"] for v in etf.values() if v.get("code")]
    q, fails = fetch_quotes(codes)
    rows = []
    for ind, v in etf.items():
        c = v.get("code")
        qq = q.get(c) or {}
        price = qq.get("price"); pre = qq.get("pre_close")
        if not price or not pre:
            continue
        closes = [float(x) for x in v["close"][-60:]]
        if len(closes) < 30:
            continue
        try:
            today_pct = float(price) / float(pre) - 1
        except (TypeError, ValueError):
            continue
        seq = closes + [float(price)]              # 历史收盘 + 实时价
        rets = [seq[k]/seq[k-1] - 1 for k in range(1, len(seq)) if seq[k-1] > 0]
        s5 = float(np.prod([1 + x for x in rets[-5:]]) - 1) if len(rets) >= 5 else np.nan
        ma7 = float(np.mean(seq[-8:-1])) if len(seq) >= 8 else np.nan
        rows.append({"industry": ind, "etf": v.get("name"), "code": c,
                     "price": float(price), "today_pct": round(today_pct*100, 2),
                     "strength5": round(s5*100, 2) if np.isfinite(s5) else None,
                     "above_ma7": bool(float(price) > ma7) if np.isfinite(ma7) else None})
    rows.sort(key=lambda x: (-(x["strength5"] if x["strength5"] is not None else -99),))
    top = rows[:5]
    bottom = rows[-3:]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"n": len(rows), "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"=== 板块强弱扫描（{len(rows)} 个行业 ETF）===")
    print("【最强 5 个】")
    for r in top:
        flag = "站上MA7" if r["above_ma7"] else "跌破MA7"
        print(f"  {r['industry']}｜今日 {r['today_pct']:+.2f}%｜5日强度 {r['strength5']:+.2f}%｜{flag}｜{r['etf']}（{r['code']}）")
    print("【最弱 3 个】")
    for r in bottom:
        flag = "站上MA7" if r["above_ma7"] else "跌破MA7"
        print(f"  {r['industry']}｜今日 {r['today_pct']:+.2f}%｜5日强度 {r['strength5']:+.2f}%｜{flag}")
    import subprocess as _sp
    # 盘中快照选股：用实时价模拟收盘，跑正版 pick_v7（结果单独存 pick_snapshot.json）
    try:
        _sr2 = _sp.run([sys.executable, str(ROOT / "scripts" / "snapshot_pick.py")],
                       cwd=ROOT, timeout=300, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
        for _l in (_sr2.stdout or "").splitlines():
            if "快照选股" in _l:
                print(_l)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 快照选股失败：{_e}", file=sys.stderr)
    try:
        _sp.run([sys.executable, str(ROOT / "scripts" / "feishu_position_sync.py")], cwd=ROOT, timeout=120)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 持仓同步失败：{_e}", file=sys.stderr)
    try:
        _tr = _sp.run([sys.executable, str(ROOT / "scripts" / "concept_watch.py")],
                      cwd=ROOT, timeout=240, capture_output=True, text=True,
                      encoding="utf-8", errors="replace")
        for _l in (_tr.stdout or "").splitlines():
            print(_l)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 概念监控失败：{_e}", file=sys.stderr)
    # 盘中情绪温度分（实时快照，供卖点闸门用）
    try:
        _sr_sent = _sp.run([sys.executable, str(ROOT / "scripts" / "sentiment_intraday.py")],
                                cwd=ROOT, timeout=180, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
        for _l in (_sr_sent.stdout or "").splitlines():
            if "情绪" in _l:
                print(_l)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 盘中情绪计算失败：{_e}", file=sys.stderr)

    try:
        # 2026-12-06：盘中监控页签已删除（feishu_intraday_sync.py 归档），不再写飞书
        pass
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 盘中监控写表失败：{_e}", file=sys.stderr)
    # 快照选股命中 → 写「每日信号」（基准日=扫描时间）
    try:
        # 2026-12-06：每日信号旧页签已合并（脚本归档），盘中快照不再写表
        pass
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 快照信号写表失败：{_e}", file=sys.stderr)
    # 每 30 分钟顺带做一次卖点判定（盘中实时价），触发即提示
    try:
        _sr = _sp.run([sys.executable, str(ROOT / "scripts" / "check_sell_v7.py")],
                      cwd=ROOT, timeout=180, capture_output=True, text=True,
                      encoding="utf-8", errors="replace")
        _lines = [x for x in (_sr.stdout or "").splitlines()
                  if x.startswith(("盘中卖出预警", "既有待卖", "盘中指数", "[暂缓]"))]
        if _sr.returncode != 0:
            print(f"[卖点] 巡检未完成（退出码 {_sr.returncode}）", file=sys.stderr)
        elif _lines:
            print("[卖点] " + " / ".join(x.strip() for x in _lines))
        else:
            print("[卖点] 未触发")
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 卖点判定失败：{_e}", file=sys.stderr)
    try:
        _sp.run([sys.executable, str(ROOT / "scripts" / "feishu_runlog_sync.py"), "--task", "盘中扫描",
                 "--status", "ok", "--note", f"行业{len(rows)}个 扫描完成"],
                cwd=ROOT, timeout=120)
    except Exception as _e:  # noqa: BLE001
        print(f"[warn] 运行日志写入失败：{_e}", file=sys.stderr)
    if fails:
        print(f"[提示] {fails} 只 ETF 行情缺失", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
