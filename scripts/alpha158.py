# -*- coding: utf-8 -*-
"""Alpha158 规格因子库（156 个量价因子 + 6 个资金/筹码因子 = 162）。

对标 Qlib 的 Alpha158 设计：同一批算子作用在 5 个窗口（5/10/20/30/60）上，
覆盖 K 线形态(KBAR)、价格位置、动量(ROC)、均线偏离(MA)、波动(STD)、
回归统计(BETA/RSQR/RESI)、极值位置(MAX/MIN/QTLU/QTLD/RANK/RSV/IMAX/IMIN)、
量价相关(CORR/CORD)、涨跌结构(CNTP/CNTN/CNTD/SUMP/SUMN/SUMD)、成交量(VMA/VSTD/WVMA/VSUMP/VSUMN/VSUMD)。

实现要点
  · 全部用 `sliding_window_view` 向量化，避免 pandas rolling.apply（后者在 5300 只 × 668 日上会慢到不可用）
  · 输出 float32、按列名有序，供 deep_alpha158.py / llm_factor_miner.py 直接消费
  · 缺失保持 NaN（不填 0：0 与"无数据"语义不同）

用法
  python scripts/alpha158.py --cache     # 计算并缓存到 data/optimize/alpha158.pkl
"""
from __future__ import annotations

import argparse
import pickle
import sys
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.screen.domain import Domain   # noqa: E402

MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"
CHIPS = ROOT / "data" / "backtest" / "cache" / "alt_chips_20240102_20261009.pkl"
MARGIN = ROOT / "data" / "margin" / "margin.pkl"
OUT = ROOT / "data" / "optimize" / "alpha158.pkl"
WINS = (5, 10, 20, 30, 60)


def _sw(a, w):
    """滑窗视图：返回 (n-w+1, w)。"""
    if len(a) < w:
        return None
    return sliding_window_view(np.asarray(a, dtype=np.float64), w)


def _roll(fn, a, w, fill=np.nan):
    sw = _sw(a, w)
    if sw is None:
        return np.full(len(a), fill)
    out = np.full(len(a), fill)
    out[w - 1:] = fn(sw)
    return out


def code_factors(o, h, l, c, amt):
    """对单只票算全部因子，返回 dict[str, np.ndarray]。"""
    n = len(c)
    f: dict[str, np.ndarray] = {}
    eps = 1e-12
    o, h, l, c, amt = (np.asarray(x, dtype=np.float64) for x in (o, h, l, c, amt))
    # ---------- KBAR（9）----------
    rng = np.maximum(h - l, eps)
    f["KMID"] = (c - o) / rng
    f["KLEN"] = rng / np.maximum(c, eps)
    f["KMID2"] = (c - o) / np.maximum(c, eps)
    f["KUP"] = (h - np.maximum(o, c)) / rng
    f["KUP2"] = (h - np.maximum(o, c)) / np.maximum(c, eps)
    f["KLOW"] = (np.minimum(o, c) - l) / rng
    f["KLOW2"] = (np.minimum(o, c) - l) / np.maximum(c, eps)
    f["KSFT"] = (2 * c - h - l) / rng
    f["KSFT2"] = (2 * c - h - l) / np.maximum(c, eps)
    # ---------- 价格位置（7）----------
    vwap = amt / np.maximum(np.ones(n), eps)      # 仅作比例基准
    f["OPEN"] = o / np.maximum(c, eps)
    f["HIGH"] = h / np.maximum(c, eps)
    f["LOW"] = l / np.maximum(c, eps)
    f["CLOSE"] = np.ones(n)
    f["VWAP"] = vwap / np.maximum(vwap, eps)
    f["VOLUME"] = np.log1p(amt)
    f["AMOUNT"] = np.log1p(amt)
    lr = np.zeros(n)
    lr[1:] = np.diff(np.log(np.maximum(c, eps)))
    lv = np.log1p(amt)
    t = np.arange(n, dtype=np.float64)

    def beta(w):
        sw_c = _sw(c, w)
        sw_t = _sw(t, w)
        if sw_c is None:
            return np.full(n, np.nan)
        tc = sw_t - sw_t.mean(1, keepdims=True)
        cc = sw_c - sw_c.mean(1, keepdims=True)
        den = (tc * tc).sum(1)
        out = np.full(n, np.nan)
        out[w - 1:] = (tc * cc).sum(1) / np.maximum(den, eps)
        return out

    def rsqr(w):
        sw_c, sw_t = _sw(c, w), _sw(t, w)
        if sw_c is None:
            return np.full(n, np.nan)
        tc, cc = sw_t - sw_t.mean(1, keepdims=True), sw_c - sw_c.mean(1, keepdims=True)
        b = (tc * cc).sum(1) / np.maximum((tc * tc).sum(1), eps)
        resid = cc - b[:, None] * tc
        out = np.full(n, np.nan)
        out[w - 1:] = 1.0 - (resid * resid).sum(1) / np.maximum((cc * cc).sum(1), eps)
        return out

    def resi(w):
        sw_c, sw_t = _sw(c, w), _sw(t, w)
        if sw_c is None:
            return np.full(n, np.nan)
        tc, cc = sw_t - sw_t.mean(1, keepdims=True), sw_c - sw_c.mean(1, keepdims=True)
        b = (tc * cc).sum(1) / np.maximum((tc * tc).sum(1), eps)
        a0 = sw_c.mean(1) - b * sw_t.mean(1)
        out = np.full(n, np.nan)
        out[w - 1:] = sw_c[:, -1] - (a0 + b * sw_t[:, -1])
        return out

    for w in WINS:
        f[f"ROC{w}"] = _roll(lambda s: s[:, -1] / np.maximum(s[:, 0], eps) - 1, c, w)
        f[f"MA{w}"] = _roll(lambda s: s.mean(1) / np.maximum(c[w - 1:], eps) if w <= n else s.mean(1),
                            c, w) if False else np.concatenate(
            [np.full(w - 1, np.nan), _sw(c, w).mean(1) / np.maximum(c[w - 1:], eps)]) if n >= w else np.full(n, np.nan)
        # ★ 长度必须为 n：填充 w-1 个 NaN + (n-w+1) 个值
        f[f"STD{w}"] = (np.concatenate([np.full(w - 1, np.nan), _sw(lr, w).std(1)])
                        if n >= w else np.full(n, np.nan))
        f[f"BETA{w}"] = beta(w)
        f[f"RSQR{w}"] = rsqr(w)
        f[f"RESI{w}"] = resi(w)
        f[f"MAX{w}"] = np.concatenate([np.full(w - 1, np.nan), _sw(h, w).max(1) / np.maximum(c[w - 1:], eps)]) if n >= w else np.full(n, np.nan)
        f[f"MIN{w}"] = np.concatenate([np.full(w - 1, np.nan), _sw(l, w).min(1) / np.maximum(c[w - 1:], eps)]) if n >= w else np.full(n, np.nan)
        f[f"QTLU{w}"] = np.concatenate([np.full(w - 1, np.nan), np.quantile(_sw(c, w), 0.8, axis=1) / np.maximum(c[w - 1:], eps)]) if n >= w else np.full(n, np.nan)
        f[f"QTLD{w}"] = np.concatenate([np.full(w - 1, np.nan), np.quantile(_sw(c, w), 0.2, axis=1) / np.maximum(c[w - 1:], eps)]) if n >= w else np.full(n, np.nan)
        f[f"RANK{w}"] = np.concatenate([np.full(w - 1, np.nan), _sw(c, w).argsort(1).argsort(1)[:, -1] / max(w - 1, 1)]) if n >= w else np.full(n, np.nan)
        f[f"RSV{w}"] = np.concatenate([np.full(w - 1, np.nan),
                                       (_sw(c, w)[:, -1] - _sw(l, w).min(1)) /
                                       np.maximum(_sw(h, w).max(1) - _sw(l, w).min(1), eps)]) if n >= w else np.full(n, np.nan)
        f[f"IMAX{w}"] = np.concatenate([np.full(w - 1, np.nan), _sw(h, w).argmax(1) / max(w - 1, 1)]) if n >= w else np.full(n, np.nan)
        f[f"IMIN{w}"] = np.concatenate([np.full(w - 1, np.nan), _sw(l, w).argmin(1) / max(w - 1, 1)]) if n >= w else np.full(n, np.nan)
        # 量价相关（对 log 量）
        swc, swv = (_sw(c, w), _sw(lv, w)) if n >= w else (None, None)
        if swc is not None:
            cc = swc - swc.mean(1, keepdims=True)
            vv = swv - swv.mean(1, keepdims=True)
            corr = (cc * vv).sum(1) / np.maximum((cc * cc).sum(1) ** 0.5 * (vv * vv).sum(1) ** 0.5, eps)
            f[f"CORR{w}"] = np.concatenate([np.full(w - 1, np.nan), corr])
            dc = np.diff(swc, axis=1)
            dv = np.diff(swv, axis=1)
            c2 = dc - dc.mean(1, keepdims=True)
            v2 = dv - dv.mean(1, keepdims=True)
            cord = (c2 * v2).sum(1) / np.maximum((c2 * c2).sum(1) ** 0.5 * (v2 * v2).sum(1) ** 0.5, eps)
            f[f"CORD{w}"] = np.concatenate([np.full(w - 1, np.nan), cord])
            up = (dc > 0).mean(1)
            dn = (dc < 0).mean(1)
            f[f"CNTP{w}"] = np.concatenate([np.full(w - 1, np.nan), up])
            f[f"CNTN{w}"] = np.concatenate([np.full(w - 1, np.nan), dn])
            f[f"CNTD{w}"] = np.concatenate([np.full(w - 1, np.nan), up - dn])
            pos = np.clip(dc, 0, None).sum(1)
            neg = np.clip(-dc, 0, None).sum(1)
            f[f"SUMP{w}"] = np.concatenate([np.full(w - 1, np.nan), pos / np.maximum(np.abs(dc).sum(1), eps)])
            f[f"SUMN{w}"] = np.concatenate([np.full(w - 1, np.nan), neg / np.maximum(np.abs(dc).sum(1), eps)])
            f[f"SUMD{w}"] = np.concatenate([np.full(w - 1, np.nan), (pos - neg) / np.maximum(np.abs(dc).sum(1), eps)])
            swa = _sw(amt, w)
            f[f"VMA{w}"] = np.concatenate([np.full(w - 1, np.nan), swa.mean(1) / np.maximum(amt[w - 1:], eps)])
            f[f"VSTD{w}"] = np.concatenate([np.full(w - 1, np.nan), swa.std(1) / np.maximum(swa.mean(1), eps)])
            wv = np.abs(dc) * swa[:, 1:]
            f[f"WVMA{w}"] = np.concatenate([np.full(w - 1, np.nan), wv.std(1) / np.maximum(wv.mean(1), eps)])
            vup = np.where(dc > 0, swa[:, 1:], 0).sum(1)
            vdn = np.where(dc < 0, swa[:, 1:], 0).sum(1)
            tot = np.maximum(vup + vdn, eps)
            f[f"VSUMP{w}"] = np.concatenate([np.full(w - 1, np.nan), vup / tot])
            f[f"VSUMN{w}"] = np.concatenate([np.full(w - 1, np.nan), vdn / tot])
            f[f"VSUMD{w}"] = np.concatenate([np.full(w - 1, np.nan), (vup - vdn) / tot])
        else:
            for k in ("CORR", "CORD", "CNTP", "CNTN", "CNTD", "SUMP", "SUMN", "SUMD",
                      "VMA", "VSTD", "WVMA", "VSUMP", "VSUMN", "VSUMD"):
                f[f"{k}{w}"] = np.full(n, np.nan)
    return f


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", action="store_true")
    a = ap.parse_args()
    mkt = pickle.load(open(MKT, "rb"))
    chips = pickle.load(open(CHIPS, "rb"))["rows"]
    margin = pickle.load(open(MARGIN, "rb"))
    flow = {}
    fs = sorted((ROOT / "data" / "alt").glob("flow_*.pkl")) if (ROOT / "data" / "alt").exists() else []
    if fs:
        try:
            flow = pickle.loads(fs[-1].read_bytes())
        except Exception:  # noqa: BLE001
            flow = {}
    days = sorted(mkt)
    dom = Domain.load(days)
    # ★ 2026-11-05：财报事件（业绩预告/快报）—— 与量价正交的信息源
    ev: dict = {}
    _evf = sorted((ROOT / "data" / "alt").glob("events_*.pkl"))
    if _evf:
        try:
            ev = pickle.loads(_evf[-1].read_bytes())
        except Exception:  # noqa: BLE001
            ev = {}
    _di = {d: i for i, d in enumerate(days)}
    fc_idx: dict[str, list] = {}
    ex_idx: dict[str, list] = {}
    for _d, _m in ev.items():
        _i = _di.get(_d)
        if _i is None:
            continue
        for _c, _v in _m.items():
            if "fc_type" in _v:
                fc_idx.setdefault(_c, []).append((_i, _v.get("fc_type", 0.0), _v.get("fc_pct", np.nan)))
            if "ex_yoy" in _v:
                ex_idx.setdefault(_c, []).append((_i, _v.get("ex_yoy", np.nan)))
    for _c in fc_idx:
        fc_idx[_c].sort()
    for _c in ex_idx:
        ex_idx[_c].sort()
    import bisect
    ser: dict[str, list] = {}
    for i, d in enumerate(days):
        for c, b in (mkt.get(d) or {}).items():
            ser.setdefault(c, []).append((i, b))

    rows_X, rows_y, rows_d, rows_c = [], [], [], []
    names = None
    for c, rs in ser.items():
        n = len(rs)
        if n < 70:
            continue
        idx = np.array([r[0] for r in rs])
        o = [float(r[1].get("open") or 0) for r in rs]
        h = [float(r[1].get("high") or 0) for r in rs]
        lo = [float(r[1].get("low") or 0) for r in rs]
        cl = [float(r[1].get("close") or 0) for r in rs]
        am = [float(r[1].get("amount") or 0) for r in rs]
        F = code_factors(o, h, lo, cl, am)
        if names is None:
            names = list(F.keys())
        M = np.column_stack([F[k] for k in names]).astype(np.float32)
        for k in range(60, n - 1 - 20):
            d = days[int(idx[k])]
            if not dom.in_domain(c, d):
                continue
            if not (am[k] / 1e5 >= 2):
                continue
            k1, k2 = int(idx[k]) + 1, int(idx[k]) + 21
            if k2 >= len(days) or idx[k + 1] != idx[k] + 1:
                continue
            b1 = (mkt.get(days[k1]) or {}).get(c)
            b2 = (mkt.get(days[k2]) or {}).get(c)
            if not b1 or not b2 or not b1.get("open") or not b2.get("open"):
                continue
            # 事件特征：距最近一次预告/快报的交易日数（越近信号越强）
            _fc = fc_idx.get(c) or []
            _ex = ex_idx.get(c) or []
            _j = bisect.bisect_right([x[0] for x in _fc], int(idx[k])) - 1
            if _j >= 0 and int(idx[k]) - _fc[_j][0] <= 120:
                _fc_days = float(int(idx[k]) - _fc[_j][0])
                _fc_type = float(_fc[_j][1])
                _fc_pct = float(_fc[_j][2]) if _fc[_j][2] == _fc[_j][2] else np.nan
            else:
                _fc_days, _fc_type, _fc_pct = np.nan, 0.0, np.nan
            _j2 = bisect.bisect_right([x[0] for x in _ex], int(idx[k])) - 1
            if _j2 >= 0 and int(idx[k]) - _ex[_j2][0] <= 120:
                _ex_days = float(int(idx[k]) - _ex[_j2][0])
                _ex_yoy = float(_ex[_j2][1]) if _ex[_j2][1] == _ex[_j2][1] else np.nan
            else:
                _ex_days, _ex_yoy = np.nan, np.nan
            extra = [
                float((((flow.get(d) or {}).get(c) or {}).get("lg")) or np.nan),
                float((((flow.get(d) or {}).get(c) or {}).get("sm")) or np.nan),
                1.0 if "lhb" in ((flow.get(d) or {}).get(c) or {}) else 0.0,
                float((chips.get(d) or {}).get(c)[1]) if (chips.get(d) or {}).get(c) else np.nan,
                float((chips.get(d) or {}).get(c)[1] - (chips.get(d) or {}).get(c)[0]) if (chips.get(d) or {}).get(c) else np.nan,
                float(((margin.get(d) or {}).get(c)) or np.nan),
                _fc_days, _fc_type, _fc_pct, _ex_days, _ex_yoy,
            ]
            rows_X.append(np.concatenate([M[k], np.array(extra, dtype=np.float32)]))
            rows_y.append(float(b2["open"]) / float(b1["open"]) - 1)
            rows_d.append(int(idx[k]))
            rows_c.append(c)
    names = names + ["mf_lg", "mf_sm", "is_lhb", "c85", "conc", "rzye",
                     "fc_days", "fc_type", "fc_pct", "ex_days", "ex_yoy"]
    X = np.vstack(rows_X).astype(np.float32)
    print(f"Alpha158：{X.shape[0]:,} 样本 × {X.shape[1]} 因子")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if a.cache:
        OUT.write_bytes(pickle.dumps({"X": X, "y": np.array(rows_y, np.float32),
                                      "d": np.array(rows_d), "c": rows_c, "names": names}))
        print(f"已缓存 → {OUT}")
    # 简单质量检查：全 NaN 或常数列
    bad = [names[j] for j in range(X.shape[1]) if not np.isfinite(X[:, j]).any()]
    const = [names[j] for j in range(X.shape[1])
             if np.isfinite(X[:, j]).any() and np.nanstd(X[:, j]) < 1e-12]
    print(f"全 NaN 列 {len(bad)}：{bad[:6]}")
    print(f"常数 列 {len(const)}：{const[:6]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
