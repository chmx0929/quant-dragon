#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v7 版插件面板数据导出（替代旧引擎的 export_quantbox_*）。

生成/覆盖 data/plugin 下 7 个文件，保持原有顶层字段名：
  quantbox_indices.json      大盘 4 指数 + MA 状态
  quantbox_concepts.json     多头概念（成员≥50）按 5 日强度排序
  quantbox_schemes.json      v7 策略清单（规则即「方案」）
  quantbox_first_limit.json  涨停/跌停家数与炸板估计（用日线近似）
  quantbox_portfolio.json    当前持仓 + 浮盈
  quantbox_health.json       数据新鲜度 + 最近信号
  quantbox_regime.json       市场状态（牛/熊/震荡/未知）+ 全市场量能
所有文件带 "engine": "v7-local" 标记，便于区分旧数据。
"""
from __future__ import annotations
import json, pickle, sys
from datetime import datetime
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DATA = ROOT / "data" / "plugin"
sys.path.insert(0, str(ROOT / "scripts"))
from config import v7 as V7  # noqa: E402
from engine.v7_exit import prior_stock_ma  # noqa: E402
from engine.v7_index import load_sse  # noqa: E402

NOW = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _mkt():
    # 独立面板只读旧行情缓存，不再导入已经退役的 P01 选股入口。
    cache = ROOT / "data/backtest/cache"
    f = cache / "marketx_live.pkl"
    if not f.exists():
        known = sorted(cache.glob("marketx_20220104_*.pkl"))
        f = known[-1] if known else f
    return {str(k): v for k, v in pickle.loads(f.read_bytes()).items()}


def _write(name: str, obj: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _ma(vals, n):
    return float(np.mean(vals[-n:])) if len(vals) >= n else None


def write_schemes(market_date: str) -> None:
    """更新本地策略说明。行情日期与采用这组规则的首个收盘日期分别记录。"""
    from engine.v7_layers import _layers

    profile = V7.online_snapshot(market_date)
    layers = _layers(market_date)
    pool = layers[0] if len(layers) == 5 else None
    market, sector, concept, stock = layers[-4:]
    # 面板只解释历史配置。正式 A21337 任务和飞书页面不读取这些结果。
    schemes = [
        {"key": "v7_breakout", "name": "P01 放量突破（历史）",
         "desc": ((pool["buy"] + "。") if pool else "") + market["buy"] + "。" + stock["buy"], "slots": V7.MAX_POS, "enabled": True},
        {"key": "v7_sector", "name": "行业过滤与强度排序",
         "desc": sector["buy"] + " " + stock["buy_why"], "enabled": True},
        {"key": "v7_concept", "name": "概念多头排列",
         "desc": concept["buy"] + "。" + concept["buy_why"], "enabled": bool(V7.CONCEPT_MODE)},
        {"key": "v7_exit", "name": "收盘卖点",
         "desc": " ".join((stock["sell"], concept["sell"], sector["sell"], market["sell"])), "enabled": True},
    ]
    _write("quantbox_schemes.json", {"generated_at": NOW, "market_date": market_date,
                                     "target_trade_date": max(market_date, profile["effective_date"]),
                                     "rule_profile": profile["profile"], "rule_effective_date": profile["effective_date"],
                                     "engine": "v7-local", "schemes": schemes})


def _index_metrics(closes):
    """按交易日对齐，均线只使用判定日之前的固定窗口。"""
    prior = closes[:-1]
    m7, m28, m56 = (prior_stock_ma(prior, n) for n in (7, 28, 56))
    cur = prior_stock_ma(closes, 1)
    prev = prior_stock_ma(prior, 1)
    if None in (cur, m7, m28, m56):
        regime = "unknown"
    elif m7 > m28 > m56:
        regime = "bull"
    elif m7 < m28 < m56:
        regime = "bear"
    else:
        regime = "range"
    def rounded(value):
        return round(value, 2) if value is not None else None

    return {"price": rounded(cur), "prevClose": rounded(prev),
            "changePct": rounded((cur / prev - 1) * 100) if cur and prev else None,
            "ma7": rounded(m7), "ma28": rounded(m28), "ma56": rounded(m56),
            "aboveMa7": cur >= m7 if cur is not None and m7 is not None else None,
            "regime": regime}


def _market_text(above_ma7):
    """指数位置只说明市场环境。是否触发清仓由生效的卖点开关决定。"""
    note = "此前 7/28/56 日上证均线排列判定牛熊，供行业及概念筛选。"
    disabled = {rule.strip() for rule in V7.DISABLE_SELL_RULES.split(",")}
    if "market_break" in disabled:
        trade = {None: "上证与 MA7 的关系未知", True: "上证收盘 ≥ MA7",
                 False: "上证收盘 < MA7，仅披露"}[above_ma7]
        note += (f"上证跌破 MA7 不触发卖出。上证收盘 ≥ MA7 且前一日情绪分 > {V7.SENT_HOLD_MAX} "
                 "才暂缓常规卖点。角色方案只暂缓回撤与到期，跟随组走弱和既有待卖继续生效。")
    else:
        trade = {None: "指数清仓条件未知", True: "指数清仓条件未触发",
                 False: "指数清仓条件触发，按持仓卖出规则执行"}[above_ma7]
        note += "上证收盘严格低于此前 7 日均线触发大盘清仓。"
    return trade, note


def write_market_panels(days, mkt):
    """仅更新四指数与市场状态面板，共用同一份上证行情。"""
    d = days[-1]
    window = days[-57:]
    try:
        closes, _, source = load_sse(window)
    except (ValueError, TypeError, RuntimeError, OSError):
        closes, source = [], {"source": "unavailable"}
    sse = _index_metrics(closes)
    indices = [{"code": "sh000001", "name": "上证指数", "market": "SH", **sse}]
    from scripts.backtest_ab_tx import _pro
    try:
        pro = _pro()
    except Exception:  # noqa: BLE001
        pro = None
    for code, sym, name in (("399001.SZ", "sz399001", "深证成指"),
                            ("399006.SZ", "sz399006", "创业板指"),
                            ("000688.SH", "sh000688", "科创50")):
        series = []
        if pro is not None:
            try:
                df = pro.index_daily(ts_code=code, start_date=window[0], end_date=d)
                by_date = dict(zip(df["trade_date"].astype(str), df["close"]))
                series = [by_date.get(day, np.nan) for day in window]
            except Exception:  # noqa: BLE001
                series = []
        indices.append({"code": sym, "name": name, "market": code[-2:], **_index_metrics(series)})
    _write("quantbox_indices.json", {"generated_at": NOW, "date": d, "source": "上证 load_sse，其他指数 Tushare",
                                     "sse_source": source["source"], "engine": "v7-local", "indices": indices})

    amt = sum(float(v.get("amount") or 0) for v in mkt[d].values()) / 1e5
    avg = np.mean([sum(float(v.get("amount") or 0) for v in mkt[x].values()) / 1e5
                   for x in days[-21:-1]]) if len(days) >= 21 else None
    trade, note = _market_text(sse["aboveMa7"])
    _write("quantbox_regime.json", {"generated_at": NOW, "date": d, "target_trade_date": d,
                                    "engine": "v7-local", "sse_source": source["source"],
                                    "regime": sse["regime"], "trade": trade,
                                    "stats": {"indexAboveMa7": sse["aboveMa7"],
                                              "amountYi": round(amt, 1),
                                              "amountVs20d": round(amt / avg, 2) if avg else None},
                                    "note": note})
    return len(indices), sse["regime"]


def main() -> int:
    mkt = _mkt()
    days = sorted(mkt)
    d = days[-1]
    index_count, regime = write_market_panels(days, mkt)

    # 概念：多头排列 + 5 日强度
    conc_path = ROOT / "data" / "ths" / "concept_daily.pkl"
    rows = []
    if conc_path.exists():
        conc = pickle.loads(conc_path.read_bytes())
        for nm, v in conc.items():
            cl = v.get("close") or []
            if len(cl) < 60:
                continue
            m7, m28, m56 = _ma(cl, 7), _ma(cl, 28), _ma(cl, 56)
            if not (m7 and m28 and m56):
                continue
            s5 = cl[-1] / cl[-6] - 1 if len(cl) >= 6 else None
            rows.append({"name": nm, "close": round(float(cl[-1]), 2),
                         "changePct": round(float(cl[-1] / cl[-2] - 1) * 100, 2) if len(cl) > 1 else None,
                         "strength5": round(s5 * 100, 2) if s5 is not None else None,
                         "bull": bool(m7 > m28 > m56)})
        rows.sort(key=lambda r: -(r["strength5"] or -99))
        _bull = [r for r in rows if r["bull"]]
        rows = _bull if _bull else rows[:10]
    _write("quantbox_concepts.json", {"generated_at": NOW, "trade_date": d, "source": "v7 concept_daily",
                                      "engine": "v7-local", "rows": rows[:80]})

    write_schemes(d)

    # 涨停统计（用日线涨幅近似）
    up = down = 0
    for v in (mkt.get(d) or {}).values():
        try:
            p = float(v.get("pct_chg") or 0)
        except (TypeError, ValueError):
            continue
        if p >= 9.5:
            up += 1
        elif p <= -9.5:
            down += 1
    _write("quantbox_first_limit.json", {"generated_at": NOW, "date": d, "next_trade_date": d,
                                         "engine": "v7-local", "limit_up": up, "limit_down": down,
                                         "note": "用日线涨幅≥9.5%近似，非交易所口径"})

    # 持仓
    pos_path = ROOT / "data/live/v7_positions.json"
    picks = []
    if pos_path.exists():
        for p in json.loads(pos_path.read_text(encoding="utf-8")).get("positions", []):
            cur = (mkt.get(d) or {}).get(p["code"]) or {}
            px = float(cur.get("close") or 0)
            entry = float(p.get("entry") or 0)
            picks.append({"code": p["code"], "name": p.get("name"), "entry": entry,
                          "price": px or None, "shares": p.get("shares"),
                          "pnlPct": round((px / entry - 1) * 100, 2) if px and entry else None,
                          "entryDate": p.get("entry_date"), "sector": p.get("sector")})
    _write("quantbox_portfolio.json", {"generated_at": NOW, "date": d, "target_trade_date": d,
                                       "engine": "v7-local", "slots": int(V7.MAX_POS), "picks": picks,
                                       "source": "v7_positions.json"})

    # 健康
    pick_path = ROOT / "reports" / "pick_v7.json"
    last_pick = {}
    if pick_path.exists():
        try:
            pj = json.loads(pick_path.read_text(encoding="utf-8"))
            last_pick = {"date": pj.get("date"), "market": pj.get("market"),
                         "n_candidates": pj.get("n_candidates")}
        except Exception:  # noqa: BLE001
            last_pick = {}
    items = [
        {"name": "日线", "latest": d, "ok": True},
        {"name": "行业ETF", "latest": _latest_pkl(ROOT / "data/etf/industry_etf.pkl"), "ok": True},
        {"name": "概念", "latest": _latest_pkl(conc_path), "ok": True},
        {"name": "最近信号", "latest": last_pick.get("date"), "ok": bool(last_pick)},
    ]
    _write("quantbox_health.json", {"generated_at": NOW, "latest_trade_date": d, "target_trade_date": d,
                                    "engine": "v7-local", "items": items,
                                    "stale": [i["name"] for i in items if i["latest"] != d]})

    print(f"[panel] v7 导出完成 date={d} 指数{index_count} 概念{len(rows)} 持仓{len(picks)} 涨停{up} 状态{regime}")
    return 0


def _latest_pkl(p: Path):
    try:
        d = pickle.loads(p.read_bytes())
        k = next(iter(d))
        return str((d[k].get("dates") or ["?"])[-1])
    except Exception:  # noqa: BLE001
        return None


if __name__ == "__main__":
    raise SystemExit(main())
