# -*- coding: utf-8 -*-
"""次日选股模型（滚动训练 + 每日 top1 + 次日回填）—— 支撑「每 24 小时一版最优」。

用户口径（2026-11-04）
  · 目标：选出**次日大涨**的票，只买 1 只（top1），次日卖出
  · 不看仓位/持有期/止盈止损
  · 要求模型**持续迭代**：每天用最新数据训练一版，给出次日 top1，并回填昨日 top1 的真实结果

标签（两个都算，训练用可执行的那个）
  y_exec = open[T+2]/open[T+1] − 1     ← 可实现收益（T+1 制度约束：T+1 买最早 T+2 卖）
  y_day  = close[T+1]/open[T+1] − 1    ← 买入当日 open→close（衡量"选股准"，但不可当日卖出）
  分类目标：is_big = 1 if y_exec ≥ 0.05（大涨）

模型
  LightGBM 二分类（大涨概率） + 回归（收益幅度），分数 = 0.5·rank(p) + 0.5·rank(ŷ)
  滚动：每 RETRAIN 个交易日重训一次，训练窗口 TRAIN_WIN 个交易日（只用当日之前的数据）

特征（全部在 T 日收盘可知）
  ret1/5/20/60、vr、tor、amt、circ、vol20、pos60、amp、gap、limit5/limit20（近 N 日涨停次数）、
  dist_limit（距理论涨停价的距离）、streak（连板数）、c85、conc、m20、mratio、mkt_ret（当日全市场中位涨幅）

输出
  data/optimize/dl_oos.jsonl     逐日回测明细（含当天 top1 及实际收益）
  data/optimize/dl_latest.json   最新一版的明日 top 5 建议（供每日买入）
用法
  python scripts/dl_nextday.py --backtest          # 滚动回测，看历史 top1 表现
  python scripts/dl_nextday.py --predict           # 训练最新一版并输出明日 top1
"""
from __future__ import annotations

import argparse
import json
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.screen.domain import Domain   # noqa: E402

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
CHIPS = ROOT / "data" / "backtest" / "cache" / "alt_chips_20240102_20261009.pkl"
MARGIN = ROOT / "data" / "margin" / "margin.pkl"
OUTDIR = ROOT / "data" / "optimize"
_LABEL = "exec1"
TRAIN_WIN = 250      # 训练窗口（交易日）
RETRAIN = 20         # 重训间隔（交易日）
COST = 0.0020

FEATS = ["ret1", "ret5", "ret20", "ret60", "vr", "tor", "amt", "circ", "vol20",
         "pos60", "amp", "gap", "limit5", "limit20", "dist_limit", "streak",
         "c85", "conc", "m20", "mratio", "mkt_ret"]


def build_panel():
    """返回按日期分组的样本：{date: [(code, feats_dict, y_exec, y_day), ...]}"""
    mkt = pickle.load(open(MKT, "rb"))
    chips = pickle.load(open(CHIPS, "rb"))["rows"]
    margin = pickle.load(open(MARGIN, "rb"))
    days = sorted(mkt)
    dom = Domain.load(days)
    di = {d: i for i, d in enumerate(days)}

    # 全市场当日中位涨幅（市场强度）
    mkt_ret = {}
    for d in days:
        vals = [float(b.get("pct_chg") or 0) for b in (mkt.get(d) or {}).values()]
        mkt_ret[d] = float(np.median(vals)) if vals else 0.0

    ser: dict[str, list] = {}
    for i, d in enumerate(days):
        for c, b in (mkt.get(d) or {}).items():
            ser.setdefault(c, []).append((i, b))

    panel: dict[str, list] = {}
    for c, rs in ser.items():
        if len(rs) < 70:
            continue
        idx = np.array([r[0] for r in rs])
        cl = np.array([float(r[1].get("close") or 0) for r in rs])
        op = np.array([float(r[1].get("open") or 0) for r in rs])
        hi = np.array([float(r[1].get("high") or 0) for r in rs])
        lo = np.array([float(r[1].get("low") or 0) for r in rs])
        amt = np.array([float(r[1].get("amount") or 0) for r in rs])
        pct = np.array([float(r[1].get("pct_chg") or 0) for r in rs])
        circ = np.array([float(r[1].get("circ_mv") or 0) for r in rs])
        tor = np.array([float(r[1].get("turnover_rate") or 0) for r in rs])
        n = len(rs)
        for k in range(61, n - 2):
            d = days[int(idx[k])]
            if not dom.in_domain(c, d):
                continue
            if not (amt[k] / 1e5 >= 2 and circ[k] / 1e4 >= 30):
                continue
            if idx[k + 1] != idx[k] + 1 or idx[k + 2] != idx[k] + 2:
                continue
            b1 = (mkt.get(days[int(idx[k]) + 1]) or {}).get(c)
            b2 = (mkt.get(days[int(idx[k]) + 2]) or {}).get(c)
            if not b1 or not b2 or not b1.get("open") or not b2.get("open") or not b1.get("close"):
                continue
            o1, o2, c1 = float(b1["open"]), float(b2["open"]), float(b1["close"])
            y_exec = o2 / o1 - 1          # 隔日：T+1开盘 → T+2开盘
            y_day = c1 / o1 - 1           # 当日：T+1开盘 → T+1收盘
            # ★ 2026-11-04（用户口径）：两日收益 = T+1开盘买入 → T+2**收盘**卖出
            #   比 y_exec 多含 T+2 的日内段（多一个交易日敞口，但少一次隔夜跳空的影响占比）
            c2 = float(b2.get("close") or 0)
            y_2d = (c2 / o1 - 1) if c2 else np.nan
            ch = (chips.get(d) or {}).get(c)
            mt = (margin.get(d) or {}).get(c)
            m20 = (margin.get(days[max(0, int(idx[k]) - 20)]) or {}).get(c)
            lim = [1 if pct[j] >= 9.5 else 0 for j in range(max(0, k - 19), k + 1)]
            streak = 0
            for j in range(k, max(0, k - 10), -1):
                if pct[j] >= 9.5:
                    streak += 1
                else:
                    break
            # 距涨停：主板 10%（用昨收算理论涨停价）
            prev_c = cl[k - 1] if cl[k - 1] else cl[k]
            dist_limit = (round(prev_c * 1.1, 2) / cl[k] - 1) if cl[k] else np.nan
            r = np.diff(np.log(cl[max(0, k - 20):k + 1]))
            hi60 = float(hi[max(0, k - 59):k + 1].max())
            lo60 = float(lo[max(0, k - 59):k + 1].min())
            amt5 = amt[max(0, k - 4):k + 1].mean()
            f = {
                "ret1": pct[k] / 100.0,
                "ret5": (cl[k] / cl[k - 5] - 1) if cl[k - 5] else np.nan,
                "ret20": (cl[k] / cl[k - 20] - 1) if cl[k - 20] else np.nan,
                "ret60": (cl[k] / cl[k - 60] - 1) if cl[k - 60] else np.nan,
                "vr": (amt[k] / amt5) if amt5 > 0 else np.nan,
                "tor": tor[k], "amt": amt[k] / 1e5, "circ": circ[k] / 1e4,
                "vol20": float(r.std() * np.sqrt(252)) if len(r) >= 20 else np.nan,
                "pos60": ((cl[k] - lo60) / (hi60 - lo60)) if hi60 > lo60 else np.nan,
                "amp": ((hi[k] - lo[k]) / cl[k]) if cl[k] else np.nan,
                "gap": (op[k] / cl[k - 1] - 1) if cl[k - 1] else np.nan,
                "limit5": sum(lim[-5:]), "limit20": sum(lim),
                "dist_limit": dist_limit, "streak": streak,
                "c85": float(ch[1]) if ch else np.nan,
                "conc": (float(ch[1]) - float(ch[0])) if ch else np.nan,
                "m20": (float(mt) / float(m20) - 1) if (mt and m20) else np.nan,
                "mratio": (float(mt) / (circ[k] * 1e4)) if (mt and circ[k]) else np.nan,
                "mkt_ret": mkt_ret.get(d, 0.0),
            }
            panel.setdefault(d, []).append((c, f, y_exec, y_day, y_2d))
    return panel, days


LABEL_IDX = {"exec1": 2, "day": 3, "two": 4}   # panel 元组的标签下标


def to_matrix(rows):
    X = np.array([[r[1][k] if r[1][k] == r[1][k] else np.nan for k in FEATS] for r in rows],
                 dtype=np.float64)
    y = np.array([r[LABEL_IDX[_LABEL]] for r in rows])
    return X, y


def fit_predict(train_rows, test_rows):
    import lightgbm as lgb
    X, y = to_matrix(train_rows)
    Xt, _ = to_matrix(test_rows)
    big = (y >= 0.05).astype(int)
    clf = lgb.LGBMClassifier(n_estimators=120, learning_rate=0.05, num_leaves=15,
                             min_child_samples=100, subsample=0.8, colsample_bytree=0.8,
                             random_state=0, verbose=-1)
    reg = lgb.LGBMRegressor(n_estimators=120, learning_rate=0.05, num_leaves=15,
                            min_child_samples=100, subsample=0.8, colsample_bytree=0.8,
                            random_state=0, verbose=-1)
    clf.fit(X, big)
    reg.fit(X, y)
    p = clf.predict_proba(Xt)[:, 1]
    r = reg.predict(Xt)
    # 分数 = 概率秩 与 预测收益秩 的平均
    rp = np.argsort(np.argsort(p)) / max(len(p) - 1, 1)
    rr = np.argsort(np.argsort(r)) / max(len(r) - 1, 1)
    return 0.5 * rp + 0.5 * rr, p, r


def run_backtest(panel, days):
    dates = sorted(panel)
    recs = []
    last_fit = -999
    for i, d in enumerate(dates):
        if i < TRAIN_WIN:
            continue
        if i - last_fit >= RETRAIN:
            train = [r for dd in dates[max(0, i - TRAIN_WIN):i] for r in panel[dd]]
            last_fit = i
        if i - last_fit >= RETRAIN or i == TRAIN_WIN:
            pass
        test = panel[d]
        if len(test) < 50:
            continue
        try:
            score, p, pre = fit_predict(train, test)
        except Exception:  # noqa: BLE001
            continue
        order = np.argsort(-score)
        top1 = test[order[0]]
        bot1 = test[order[-1]]
        recs.append({"date": d, "code": top1[0], "score": float(score[order[0]]),
                     "p_big": float(p[order[0]]), "pred": float(pre[order[0]]),
                     "y_exec": top1[2], "y_day": top1[3], "y_2d": top1[4],
                     "bot_exec": bot1[2], "bot_2d": bot1[4], "bot_code": bot1[0],
                     "universe": len(test)})
    return recs


def summarize(recs, tag):
    if not recs:
        print(f"{tag}: 无结果")
        return
    _key = {"exec1": "y_exec", "day": "y_day", "two": "y_2d"}[_LABEL]
    ye = np.array([r[_key] for r in recs])
    yd = np.array([r["y_day"] for r in recs])
    big = (ye >= 0.05).mean() * 100
    limit = (yd >= 0.095).mean() * 100
    eq = 1.0
    for x in ye:
        eq *= (1 + x - COST)
    ann = (eq ** (252 / len(ye)) - 1) * 100 if len(ye) else 0
    _bk = "bot_exec" if _LABEL != "two" else "bot_2d"
    _bv = np.array([r[_bk] for r in recs if r.get(_bk) == r.get(_bk)])
    if len(_bv):
        print(f"      [对照] 模型最差的一只 均 {_bv.mean()*100:+.3f}% 胜率 {( _bv>0).mean()*100:.1f}% "
              f"⇒ 反向差值的反向 = {(ye.mean()-_bv.mean())*100:+.3f}pp")
    print(f"{tag}: {len(recs)}天  次日可实现收益 均 {ye.mean()*100:+.3f}% 中位 {np.median(ye)*100:+.3f}% "
          f"胜率 {(ye>0).mean()*100:.1f}%")
    print(f"      当日 open→close 均 {yd.mean()*100:+.3f}%  涨停命中 {(yd>=0.095).mean()*100:.1f}%  "
          f"大涨(≥5%) {big:.1f}%")
    print(f"      最好 {ye.max()*100:+.2f}%  最差 {ye.min()*100:+.2f}%  "
          f"扣成本累计 {(eq-1)*100:+.1f}%  年化 {ann:+.1f}%")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--predict", action="store_true")
    ap.add_argument("--label", default="exec1", choices=["exec1", "day", "two"],
                    help="训练标签：exec1=隔日开盘→开盘(默认) / day=当日开盘→收盘 / two=两日开盘→收盘")
    a = ap.parse_args()
    global _LABEL
    _LABEL = a.label
    OUTDIR.mkdir(parents=True, exist_ok=True)
    panel, days = build_panel()
    print(f"面板：{len(panel)} 个交易日 · 平均每日 {sum(len(v) for v in panel.values())//max(len(panel),1)} 只")

    if a.backtest or not a.predict:
        recs = run_backtest(panel, days)
        with (OUTDIR / "dl_oos.jsonl").open("w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **r},
                                   ensure_ascii=False) + "\n")
        half = len(recs) // 2
        summarize(recs[:half], "前半段")
        summarize(recs[half:], "后半段")
        summarize(recs, "全段  ")

    if a.predict:
        dates = sorted(panel)
        train = [r for dd in dates[-TRAIN_WIN:] for r in panel[dd]]
        test = panel[dates[-1]]
        score, p, pre = fit_predict(train, test)
        order = np.argsort(-score)
        top = [{"code": test[j][0], "score": float(score[j]),
                "p_big": float(p[j]), "pred": float(pre[j])} for j in order[:5]]
        # ★ 次日回填：上一次输出的 top1，用今日已实现数据结算，写入真实战绩台账
        try:
            prev_fp = OUTDIR / "dl_latest.json"
            if prev_fp.exists():
                prev = json.loads(prev_fp.read_text(encoding="utf-8"))
                sd, pc = prev.get("signal_date"), (prev.get("top5") or [{}])[0].get("code")
                if sd and pc and sd < dates[-1]:
                    mkt2 = pickle.load(open(MKT, "rb"))
                    d2 = sorted(mkt2)
                    if sd in d2:
                        k = d2.index(sd)
                        if k + 2 < len(d2):
                            b1 = (mkt2.get(d2[k + 1]) or {}).get(pc)
                            b2 = (mkt2.get(d2[k + 2]) or {}).get(pc)
                            if b1 and b2 and b1.get("open") and b2.get("open"):
                                y = float(b2["open"]) / float(b1["open"]) - 1
                                with (OUTDIR / "dl_track.jsonl").open("a", encoding="utf-8") as ft:
                                    ft.write(json.dumps({
                                        "signal_date": sd, "code": pc,
                                        "buy_date": d2[k + 1], "sell_date": d2[k + 2],
                                        "realized": round(y, 6),
                                        "settled_at": datetime.now().isoformat(timespec="seconds"),
                                    }, ensure_ascii=False) + "\n")
                                print(f"[回填] {sd} 的 top1 {pc} 已结算：{y*100:+.2f}%")
        except Exception as e:  # noqa: BLE001
            print(f"[回填] 跳过（{type(e).__name__}）")

        out = {"trained_at": datetime.now().isoformat(timespec="seconds"),
               "signal_date": dates[-1], "feats": FEATS, "top5": top}
        (OUTDIR / "dl_latest.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                               encoding="utf-8")
        print(f"\n最新一版（信号日 {dates[-1]}）明日 top5：")
        for i, t in enumerate(top, 1):
            print(f"  {i}. {t['code']}  p(≥5%)={t['p_big']:.3f}  预测 {t['pred']*100:+.2f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
