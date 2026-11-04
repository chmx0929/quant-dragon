# -*- coding: utf-8 -*-
"""次日 top1 选股 v2：Alpha101 风格特征集（~45 个）+ LightGBM **LambdaRank**。

相对 v1 的两处根本改动
  ① 特征：从 21 个扩到 45 个，覆盖反转/动量/波动/流动性/位置/形态/筹码/融资/市场强度，
     参考 WorldQuant Alpha101 与 Qlib Alpha158 的常见构造（均为纯量价可得）。
  ② 模型：从「回归 + 二分类」改为 **LambdaRank 排序学习**。
     理由：我们的目标是"每天把最好的那只排到第一"，这是排序问题而非回归问题；
     回归会把大量中等样本的噪声混进来，排序目标只看组内相对次序。
     组 = 每个交易日，相关性标签 = 当日 y_exec 的分位桶（0~4）。

标签
  y_exec = open[T+2]/open[T+1] − 1（可实现：T+1 买、T+2 卖）
  相关性桶：按当日截面分位切成 0/1/2/3/4 五档

用法
  python scripts/alpha_rank.py --backtest
  python scripts/alpha_rank.py --predict
"""
from __future__ import annotations

import argparse
import json
import pickle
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
FLOW_GLOB = "flow_*.pkl"     # 资金流/龙虎榜/大宗（scripts/fetch_alt_flow.py 产出）
OUTDIR = ROOT / "data" / "optimize"
TRAIN_WIN, RETRAIN, COST = 250, 20, 0.0020
# ★ 2026-11-04：波动惩罚 λ 网格。排序分数 = rank(模型分) − λ·rank(std20)，
#   目的是压波动、改善**几何**收益（v3 算术 +0.685%/天 但年化波动 122%，复利被拖累）。
LAMS = (0.0, 0.3, 0.5, 1.0)
OOS_FROM = ""
SEED = 0        # 固定随机种子（配合 n_jobs=1 保证可复现）
HORIZON = 1     # 持有交易日数：买 open[T+1] → 卖 open[T+1+HORIZON]

FEATS = ["ret1", "ret2", "ret3", "ret5", "ret10", "ret20", "ret60",
         "std10", "std20", "std60", "amp5", "amp20", "hl20",
         "vr", "vr20", "tor", "tor_chg", "ln_amt20", "circ",
         "pos20", "pos60", "dma5", "dma10", "dma20", "dma60",
         "upsh", "dnsh", "body", "gap", "max20_d", "min20_d", "nh20",
         "up_days", "limit5", "limit20", "streak",
         "c85", "c15", "conc", "m20", "mratio", "mkt_ret", "rel_ret1",
         # ★ 2026-11-04 v3：非量价信息（资金流 / 龙虎榜 / 大宗交易）
         "mf_lg", "mf_elg", "mf_sm", "mf_lg5", "mf_elg5", "mf_sm5",
         "lhb_net", "lhb_cnt20", "bt_prem"]
# ★ 2026-11-04 实测：加市场状态特征（涨停家数/上涨占比/成交额变化/全市场波动）后，
#   2026 真样本外 N=1 均值从 +0.392% 恶化到 -0.438%（累计 -20.2% → -84.2%）。
#   ⇒ 默认**不进特征集**；需要时用 --mkt-feats 打开做对照。
MKT_FEATS = ["mkt_limit_cnt", "mkt_up_ratio", "mkt_amt_chg", "mkt_std20"]


def _fv(flow, d, c, key):
    v = (flow.get(d) or {}).get(c) or {}
    x = v.get(key)
    return float(x) if isinstance(x, (int, float)) else np.nan


def _fsum(flow, days, k, c, key, n):
    vals = []
    for j in range(max(0, k - n + 1), k + 1):
        v = (flow.get(days[j]) or {}).get(c) or {}
        x = v.get(key)
        if isinstance(x, (int, float)):
            vals.append(float(x))
    return float(np.sum(vals)) if vals else np.nan


def _fcnt(flow, days, k, c, key, n):
    n_hit = 0
    for j in range(max(0, k - n + 1), k + 1):
        v = (flow.get(days[j]) or {}).get(c) or {}
        if key in v:
            n_hit += 1
    return float(n_hit)


def build():
    mkt = pickle.load(open(MKT, "rb"))
    chips = pickle.load(open(CHIPS, "rb"))["rows"]
    margin = pickle.load(open(MARGIN, "rb"))
    flow: dict = {}
    _fs = sorted((ROOT / "data" / "alt").glob(FLOW_GLOB)) if (ROOT / "data" / "alt").exists() else []
    if _fs:
        try:
            flow = pickle.loads(_fs[-1].read_bytes())
        except Exception:  # noqa: BLE001
            flow = {}
    days = sorted(mkt)
    dom = Domain.load(days)
    _pcts = {d: [float(b.get("pct_chg") or 0) for b in (mkt.get(d) or {}).values()]
             for d in days}
    mkt_ret = {d: float(np.median(v)) if v else 0.0 for d, v in _pcts.items()}
    # 市场状态：涨停家数 / 上涨占比 / 成交额变化 / 全市场波动
    mkt_state = {}
    _amts = []
    for i, d in enumerate(days):
        v = _pcts.get(d) or []
        lim_cnt = float(sum(1 for x in v if x >= 9.5))
        up_ratio = float(sum(1 for x in v if x > 0) / len(v)) if v else 0.5
        tot_amt = sum(float(b.get("amount") or 0) for b in (mkt.get(d) or {}).values())
        _amts.append(tot_amt)
        amt_chg = (tot_amt / float(np.mean(_amts[-21:-1])) - 1) if i >= 21 and np.mean(_amts[-21:-1]) > 0 else np.nan
        mkt_state[d] = (lim_cnt, up_ratio, amt_chg,
                        float(np.std(v)) if len(v) > 10 else np.nan)
    ser: dict[str, list] = {}
    for i, d in enumerate(days):
        for c, b in (mkt.get(d) or {}).items():
            ser.setdefault(c, []).append((i, b))

    panel: dict[str, list] = {}
    for c, rs in ser.items():
        if len(rs) < 70:
            continue
        idx = np.array([r[0] for r in rs])
        o = np.array([float(r[1].get("open") or 0) for r in rs])
        h = np.array([float(r[1].get("high") or 0) for r in rs])
        lo = np.array([float(r[1].get("low") or 0) for r in rs])
        cl = np.array([float(r[1].get("close") or 0) for r in rs])
        amt = np.array([float(r[1].get("amount") or 0) for r in rs])
        pct = np.array([float(r[1].get("pct_chg") or 0) for r in rs])
        circ = np.array([float(r[1].get("circ_mv") or 0) for r in rs])
        tor = np.array([float(r[1].get("turnover_rate") or 0) for r in rs])
        n = len(rs)
        lr = np.diff(np.log(np.maximum(cl, 1e-9)))
        for k in range(61, n - 1 - HORIZON):
            d = days[int(idx[k])]
            if not dom.in_domain(c, d):
                continue
            if not (amt[k] / 1e5 >= 2 and circ[k] / 1e4 >= 30):
                continue
            _k1 = int(idx[k]) + 1
            _k2 = _k1 + HORIZON
            if _k2 >= len(days) or idx[k + 1] != idx[k] + 1:
                continue
            b1 = (mkt.get(days[_k1]) or {}).get(c)
            b2 = (mkt.get(days[_k2]) or {}).get(c)
            if not b1 or not b2 or not b1.get("open") or not b2.get("open"):
                continue
            y = float(b2["open"]) / float(b1["open"]) - 1
            C, L, H = cl[k], lo[k], h[k]
            ma = lambda w: cl[max(0, k - w + 1):k + 1].mean()
            sd = lambda w: float(lr[max(0, k - w + 1):k].std()) if k >= w else np.nan
            s5 = lr[max(0, k - 4):k].std()
            amt5 = amt[max(0, k - 4):k + 1].mean()
            amt20 = amt[max(0, k - 19):k + 1].mean()
            hi20 = float(h[max(0, k - 19):k + 1].max())
            lo20 = float(lo[max(0, k - 19):k + 1].min())
            hi60 = float(h[max(0, k - 59):k + 1].max())
            lo60 = float(lo[max(0, k - 59):k + 1].min())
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
            up = 0
            for j in range(k, max(0, k - 9), -1):
                if cl[j] >= cl[j - 1]:
                    up += 1
                else:
                    break
            body = (C - o[k]) / C if C else np.nan
            f = {
                "ret1": pct[k] / 100, "ret2": (C / cl[k - 2] - 1) if cl[k - 2] else np.nan,
                "ret3": (C / cl[k - 3] - 1) if cl[k - 3] else np.nan,
                "ret5": (C / cl[k - 5] - 1) if cl[k - 5] else np.nan,
                "ret10": (C / cl[k - 10] - 1) if cl[k - 10] else np.nan,
                "ret20": (C / cl[k - 20] - 1) if cl[k - 20] else np.nan,
                "ret60": (C / cl[k - 60] - 1) if cl[k - 60] else np.nan,
                "std10": sd(10) * np.sqrt(252), "std20": sd(20) * np.sqrt(252),
                "std60": sd(60) * np.sqrt(252),
                "amp5": float(((h[k - 4:k + 1] - lo[k - 4:k + 1]) / np.maximum(cl[k - 4:k + 1], 1e-9)).mean()),
                "amp20": float(((h[k - 19:k + 1] - lo[k - 19:k + 1]) / np.maximum(cl[k - 19:k + 1], 1e-9)).mean()),
                "hl20": (hi20 - lo20) / C if C else np.nan,
                "vr": (amt[k] / amt5) if amt5 > 0 else np.nan,
                "vr20": (amt[k] / amt20) if amt20 > 0 else np.nan,
                "tor": tor[k],
                "tor_chg": (tor[k] / tor[max(0, k - 4):k + 1].mean() - 1) if tor[max(0, k - 5):k].mean() > 0 else np.nan,
                "ln_amt20": np.log(amt20 + 1), "circ": circ[k] / 1e4,
                "pos20": ((C - lo20) / (hi20 - lo20)) if hi20 > lo20 else np.nan,
                "pos60": ((C - lo60) / (hi60 - lo60)) if hi60 > lo60 else np.nan,
                "dma5": (C / ma(5) - 1) * 100 if ma(5) else np.nan,
                "dma10": (C / ma(10) - 1) * 100 if ma(10) else np.nan,
                "dma20": (C / ma(20) - 1) * 100 if ma(20) else np.nan,
                "dma60": (C / ma(60) - 1) * 100 if ma(60) else np.nan,
                "upsh": (H - max(o[k], C)) / C if C else np.nan,
                "dnsh": (min(o[k], C) - L) / C if C else np.nan,
                "body": body, "gap": (o[k] / cl[k - 1] - 1) if cl[k - 1] else np.nan,
                "max20_d": (hi20 / C - 1) if C else np.nan,
                "min20_d": (C / lo20 - 1) if lo20 else np.nan,
                "nh20": 1.0 if C >= hi20 else 0.0,
                "up_days": up, "limit5": sum(lim[-5:]), "limit20": sum(lim),
                "streak": streak,
                "c85": float(ch[1]) if ch else np.nan,
                "c15": float(ch[0]) if ch else np.nan,
                "conc": (float(ch[1]) - float(ch[0])) if ch else np.nan,
                "m20": (float(mt) / float(m20) - 1) if (mt and m20) else np.nan,
                "mratio": (float(mt) / (circ[k] * 1e4)) if (mt and circ[k]) else np.nan,
                "mkt_ret": mkt_ret.get(d, 0.0),
                "rel_ret1": pct[k] / 100 - mkt_ret.get(d, 0.0) / 100,
                # ---- 资金流/龙虎榜/大宗（缺失则 NaN，不填 0：0 是"净额为零"，与"没有数据"不同）----
                "mf_lg": _fv(flow, d, c, "lg"),
                "mf_elg": _fv(flow, d, c, "elg"),
                "mf_sm": _fv(flow, d, c, "sm"),
                "mf_lg5": _fsum(flow, days, int(idx[k]), c, "lg", 5),
                "mf_elg5": _fsum(flow, days, int(idx[k]), c, "elg", 5),
                "mf_sm5": _fsum(flow, days, int(idx[k]), c, "sm", 5),
                "lhb_net": _fv(flow, d, c, "lhb"),
                "lhb_cnt20": _fcnt(flow, days, int(idx[k]), c, "lhb", 20),
                "bt_prem": _fv(flow, d, c, "bt"),
                "mkt_limit_cnt": _ms[0] if (_ms := mkt_state.get(d, (np.nan,) * 4)) else np.nan,
                "mkt_up_ratio": _ms[1], "mkt_amt_chg": _ms[2], "mkt_std20": _ms[3],
            }
            panel.setdefault(d, []).append((c, f, y))
    return panel, days


def mat(rows):
    X = np.array([[r[1].get(k, np.nan) if r[1].get(k, np.nan) == r[1].get(k, np.nan) else np.nan
                   for k in FEATS] for r in rows], dtype=np.float64)
    y = np.array([r[2] for r in rows])
    return X, y


def train_rank(groups_rows):
    """groups_rows: list of (X, y) 每组=一个交易日。返回训练好的 model。"""
    import lightgbm as lgb
    Xs, ys, gs = [], [], []
    for X, y in groups_rows:
        if len(y) < 20:
            continue
        q = np.quantile(y, [0.2, 0.4, 0.6, 0.8])
        lab = np.digitize(y, q)          # 0..4
        Xs.append(X)
        ys.append(lab)
        gs.append(len(y))
    if not Xs:
        return None
    # ★ 2026-11-05 去不确定性：LightGBM 多线程的直方图归约顺序会影响分裂点，
    #   导致同一配置两次运行结果差一倍（实测 +53.5% vs +28.5%）。
    #   固定 n_jobs=1 + deterministic + force_row_wise 后应逐位可复现。
    m = lgb.LGBMRanker(objective="lambdarank", n_estimators=200, learning_rate=0.05,
                       num_leaves=15, min_child_samples=100, subsample=0.8,
                       colsample_bytree=0.8, random_state=SEED, verbose=-1,
                       label_gain=[0, 1, 3, 7, 15],
                       n_jobs=1, deterministic=True, force_row_wise=True)
    m.fit(np.vstack(Xs), np.concatenate(ys), group=gs)
    return m


def _rk(v):
    """截面秩（0~1），NaN 视为中性 0.5。"""
    m = np.isfinite(v)
    out = np.full(len(v), 0.5)
    if m.sum() > 1:
        out[m] = np.argsort(np.argsort(v[m])) / (m.sum() - 1)
    return out


def backtest(panel, days):
    """一次训练，同时评估多个波动惩罚 λ（避免重复训练）。"""
    dates = sorted(panel)
    recs = {lam: [] for lam in LAMS}
    model, last = None, -999
    vi = FEATS.index("std20")
    for i, d in enumerate(dates):
        if i < TRAIN_WIN:
            continue
        if model is None or i - last >= RETRAIN:
            model = train_rank([mat(panel[dd]) for dd in dates[i - TRAIN_WIN:i]])
            last = i
        test = panel[d]
        if model is None or len(test) < 50:
            continue
        Xt, yt = mat(test)
        s = model.predict(Xt)
        rs = _rk(s)
        rv = _rk(Xt[:, vi])
        for lam in LAMS:
            sc = rs - lam * rv
            od = np.argsort(-sc)
            top10 = [float(yt[j]) for j in od[:10]]
            recs[lam].append({"date": d, "code": test[int(od[0])][0],
                              "y_exec": float(yt[int(od[0])]), "top10": top10})
    return recs


def summarize(recs, tag):
    """按不同持仓数 N 汇总：算术均值 vs 复利（波动拖累一目了然）。"""
    if not recs:
        print(f"{tag}: 无")
        return
    print(f"{tag}（{len(recs)} 天）")
    for N in (1, 3, 5, 10):
        vals = []
        for r in recs:
            t = r.get("top10") or []
            if len(t) < N:
                continue
            vals.append(sum(t[:N]) / N)
        if not vals:
            continue
        y = np.array(vals)
        eq = 1.0
        for x in y:
            eq *= (1 + x - COST)
        ann = (eq ** (252 / len(y)) - 1) * 100
        vol = y.std() * np.sqrt(252) * 100
        print(f"  N={N:<3d} 均 {y.mean()*100:+.3f}% 中位 {np.median(y)*100:+.3f}% "
              f"胜率 {(y>0).mean()*100:4.1f}% 年化波动 {vol:5.1f}% "
              f"累计 {(eq-1)*100:+8.1f}% 年化 {ann:+7.1f}%")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backtest", action="store_true")
    ap.add_argument("--predict", action="store_true")
    ap.add_argument("--retrain", type=int, default=None, help="重训间隔（交易日），默认 RETRAIN=20")
    ap.add_argument("--train-win", type=int, default=None, help="训练窗口，默认 250")
    ap.add_argument("--horizon", type=int, default=1,
                    help="持有交易日数（买 T+1 开盘 → 卖 T+1+H 开盘）；默认 1")
    ap.add_argument("--seed", type=int, default=0, help="随机种子（默认 0；用于测运行间方差）")
    ap.add_argument("--mkt-feats", action="store_true",
                    help="启用市场状态特征（默认关：实测 2026 反而更差）")
    ap.add_argument("--oos-from", default=None, help="只统计该日期之后的表现（真样本外），如 20260101")
    a = ap.parse_args()
    OUTDIR.mkdir(parents=True, exist_ok=True)
    global RETRAIN, TRAIN_WIN, OOS_FROM
    global HORIZON, SEED
    HORIZON = int(a.horizon or 1)
    SEED = int(a.seed)
    if a.retrain:
        RETRAIN = int(a.retrain)
    if a.train_win:
        TRAIN_WIN = int(a.train_win)
    OOS_FROM = a.oos_from or ""
    if getattr(a, "mkt_feats", False):
        FEATS.extend(MKT_FEATS)
        print(f"⚠ 已启用市场状态特征（+{len(MKT_FEATS)}），实测 2026 会变差，仅供对照")
    print(f"配置：持有 {HORIZON} 日 / 重训 {RETRAIN} 日 / 窗口 {TRAIN_WIN} 日 / OOS 起 {OOS_FROM or '全段'}")
    panel, days = build()
    print(f"面板 {len(panel)} 天 / {len(FEATS)} 特征 / 日均 "
          f"{sum(len(v) for v in panel.values())//max(len(panel),1)} 只")
    if a.backtest or not a.predict:
        allrecs = backtest(panel, days)
        base = allrecs[LAMS[0]]
        (OUTDIR / "alpha_rank.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in base), encoding="utf-8")
        for lam in LAMS:
            print(f"\n===== 波动惩罚 λ={lam} =====")
            rs = [x for x in allrecs[lam] if (not OOS_FROM or x["date"] >= OOS_FROM)]
            h = len(rs) // 2
            summarize(rs[:h], "前半")
            summarize(rs[h:], "后半")
            summarize(rs, "全段")
    if a.predict:
        dates = sorted(panel)
        m = train_rank([mat(panel[dd]) for dd in dates[-TRAIN_WIN:]])
        Xt, yt = mat(panel[dates[-1]])
        s = m.predict(Xt)
        o = np.argsort(-s)[:5]
        out = {"trained_at": datetime.now().isoformat(timespec="seconds"),
               "signal_date": dates[-1], "n_feats": len(FEATS),
               "top5": [{"code": panel[dates[-1]][j][0], "score": float(s[j])} for j in o]}
        (OUTDIR / "alpha_rank_latest.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n最新一版（{dates[-1]}）top5：")
        for i, t in enumerate(out["top5"], 1):
            print(f"  {i}. {t['code']}  score={t['score']:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
