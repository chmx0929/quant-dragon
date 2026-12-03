# -*- coding: utf-8 -*-
"""机构化全市场 PIT 离线基线：历史上市/退市/ST + 复权标签 + 多源特征 + 滚动训练。

与当前主题模型的区别
- 不使用当前 THS 成分快照，主题前视不再进入候选池；
- 股票池由 stock_basic + namechange 按日重建（主板、上市满60交易日、非ST、未退市）；
- 复权用 pre_close 构造总收益价格链，避免公司行动形成假收益；
- 候选门槛仍复用 TX.la_check，和当前低吸逻辑同源；
- 可切换 base / inst 两套特征：inst 叠加筹码、资金流持续性、财务 PIT、
  财报事件、行业中性相对强弱、市场 breadth 与分析师预期（rc_* 四因子，共 49 维）；
- 异构特征集 `--hetero`：Ridge 用全维、LGBM/HGB 剔除 rc 因子（45 维），
  避免分析师因子的缺失/极端值拖累树模型；
- 时间衰减 `--half-life N`：训练样本按 N 个交易日半衰期加权，近期样本权重更高；
- 主板可执行 `--main-only`：训练/预测覆盖全市场，买入仅限
  600/601/603/605/000/001/002/003，排除科创/创业/北交/ST；
- 三折 walk-forward，训练折按标签长度 purge（`--embargo-days` 可再加 embargo），
  缺失值按训练折中位数填补。

实验资产（默认不进特征集，均已被实测否证）：
  - `factor_lab.pkl` 的 258 个候选因子，取前 10 接入 59 维 → −20.7%/43.5%；
  - `rp_score`（板块内选代表 + 板块间 ICIR 风险平价）→ 50 维 −3.1%/35.0%；
  - 两者都说明「维度堆叠 / 线性再合成」不提升，49 维仍是当前最优特征集。

研究离线运行，**不覆盖生产** `quant/excess_ridge.py` 与 `config/strategy.py`。
运行：python research/institutional/institutional_model.py --feature-set inst
（2026-11-08 由 scripts/ 整体移入 research/institutional/，本文件不再属于线上 A 链路。）
"""
from __future__ import annotations

import argparse
import bisect
import json
import math
import pickle
import statistics
import sys
import warnings
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_RC_PATH = ROOT / "data" / "backtest" / "cache" / "rc_factors.pkl"


def _load_rc():
    if not _RC_PATH.exists():
        return {}
    try:
        import pandas as _pd
        return _pd.read_pickle(_RC_PATH)
    except Exception as e:  # noqa: BLE001
        print(f"[rc] 因子加载失败：{e}", file=sys.stderr)
        return {}


RC_MAP = _load_rc()
_FL_PATH = ROOT / "data" / "backtest" / "cache" / "factor_lab_top.pkl"


def _load_fl():
    if not _FL_PATH.exists():
        return {}
    try:
        import pandas as _pd
        return _pd.read_pickle(_FL_PATH)
    except Exception as e:  # noqa: BLE001
        print(f"[lab] 因子加载失败：{e}", file=sys.stderr)
        return {}


FL_MAP = _load_fl()
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B
from config.settings import MAIN_BOARD_PREFIX
from quant.backtest.short_horizon import ShortConfig, simulate, valid_bar
from quant.backtest.total_return import open_to_open_tr
from scripts.short_optimize import _c_all3

warnings.filterwarnings("ignore", message="X does not have valid feature names")

CACHE = B.CACHE_DIR
META_CACHE = CACHE / "pit_stock_meta.pkl"
ALT_CACHE = CACHE / "alt_20240102_20261009.pkl"
FLOW_CACHE = ROOT / "data" / "alt" / "flow_20220104-20261106.pkl"
EVENTS_CACHE = ROOT / "data" / "alt" / "events_20240102-20261027.pkl"
FIN_CACHE = CACHE / "fin_panel.pkl"
TECH_CACHE = CACHE / "stk_factor_panel.pkl"
FINA_CACHE = CACHE / "fina_ext_panel.pkl"
FC_CACHE = CACHE / "forecast_panel.pkl"

# 基础特征：与生产 Ridge 的 13 个 prod 特征同源（量价/环境/c3_rank），
# 再叠加本项目已有的估值、筹码与资金流字段。
FEATURES_BASE = [
    "dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos",
    "rc_cov_30", "rc_org_30", "rc_eps_rev_90", "rc_buy_30", "rp_score",
    "turnover", "lncirc", "gap", "atr_pct", "idx_pct", "regime_up", "regime_down",
    "pe_ttm", "pb", "tor_free", "lg", "elg", "sm", "lhb", "bt", "c3_rank",
]
# 机构化增量特征：PIT 财务、事件新鲜度、资金流持续性、行业/市场中性、breadth。
FEATURES_INST_EXTRA = [
    "win_rate", "cost15_dev", "cost85_dev", "mf_net_ratio", "mf_lg_ratio", "hot_rank",
    "lg5", "elg5", "sm5", "lg_acc", "has_lhb", "has_bt",
    "roe", "ocf_to_np", "fin_age", "fc_pct", "event_age",
    "rel5", "ind_rel", "breadth", "lu_ratio",
]
from scripts.fetch_stk_factor import FIELDS as _SF_FIELDS
from scripts.fetch_fina_ext import FIN_COLS
SF_COLS = list(_SF_FIELDS[1:])
# 财务列由 scripts/fetch_fina_ext.py 定义（40 列），此处直接复用
FIN_FEATURES = ["fin_" + c for c in FIN_COLS] + ["fc_mid", "fc_age"]
EXTRA_V3 = ["mom5", "mom10", "mom20", "vol20", "rsi14", "amt_ratio", "close_pos",
            "lg10", "elg10", "sm10", "mf_vol", "hl_range", "upper_shadow"]
TECH_FEATURES = ["sf_" + c for c in SF_COLS]
FEATURES = FEATURES_BASE + FEATURES_INST_EXTRA          # 45 维（不含技术指标）
FEATURES_TECH = FEATURES + TECH_FEATURES                # 58 维（+13 技术指标）
FEATURES_FIN = FEATURES + FIN_FEATURES                  # 财务/预告
FEATURES_ALL = FEATURES_FIN + TECH_FEATURES + EXTRA_V3  # 158 维总集


def _num(v, default=float("nan")):
    """数值转换：缺失/非法返回 default（inst 特征默认 NaN，不伪造成 0）。"""
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def _meta(pro):
    """历史股票状态：list/delist + ST 区间 + 申万行业（v2 增加 industry）。"""
    if META_CACHE.exists():
        cached = pickle.loads(META_CACHE.read_bytes())
        stocks = cached.get("stocks") or {}
        if stocks and all("industry" in v for v in list(stocks.values())[:20]):
            return cached
    fields = "ts_code,name,list_date,delist_date,list_status,industry"
    frames = [pro.stock_basic(exchange="", list_status=s, fields=fields) for s in ("L", "D", "P")]
    stocks = {}
    for df in frames:
        for _, r in df.iterrows():
            code = str(r["ts_code"])
            if code.split(".")[0][:3] not in MAIN_BOARD_PREFIX:
                continue
            stocks[code] = {"name": str(r.get("name") or ""),
                            "list": str(r.get("list_date") or ""),
                            "delist": str(r.get("delist_date") or "99999999"),
                            "industry": str(r.get("industry") or "未知")}
    nc = pro.namechange(start_date="20230101", fields="ts_code,name,start_date,end_date,change_reason")
    st_periods = defaultdict(list)
    for _, r in nc.iterrows():
        code = str(r["ts_code"])
        if "ST" not in str(r.get("name") or "").upper():
            continue
        st_periods[code].append((str(r.get("start_date") or ""),
                                 str(r.get("end_date") or "99999999")))
    out = {"stocks": stocks, "st": dict(st_periods), "version": 2}
    META_CACHE.write_bytes(pickle.dumps(out))
    return out


def _is_st(meta, code, day):
    if any(a <= day <= b for a, b in meta["st"].get(code, [])):
        return True
    # 当前名称仍为 ST 且更名接口未覆盖时，保守剔除；宁可少样本，不把风险股混入。
    return "ST" in meta["stocks"].get(code, {}).get("name", "").upper() and not meta["st"].get(code)


def _load_aux():
    def try_load(p, default):
        f = Path(p)
        return pickle.loads(f.read_bytes()) if f.exists() else default
    return {
        "alt": try_load(ALT_CACHE, {"cols": [], "rows": {}}),
        "flow": try_load(FLOW_CACHE, {}),
        "events": try_load(EVENTS_CACHE, {}),
        "fin": try_load(FIN_CACHE, {}),
        "tech": try_load(TECH_CACHE, {}),
        "fina": try_load(FINA_CACHE, {}),
        "fc": try_load(FC_CACHE, {}),
    }


def _features_one(code, day, row, hist, ctx):
    """hist 为 [(amount, tr_close, raw_high, raw_low, raw_close)]，已含当日。"""
    if len(hist) < 21:
        return None
    amts = [x[0] for x in hist]
    closes = [x[1] for x in hist]
    ma20 = sum(closes[-20:]) / 20
    last = closes[-1]
    dist = (last / ma20 - 1) * 100 if ma20 else 0.0
    a5 = sum(amts[-6:-1]) / 5
    a20 = sum(amts[-21:-1]) / 20
    vr = float(row.get("amount") or 0) / a5 if a5 else 1.0
    hi, lo = hist[-1][2], hist[-1][3]
    span = hi - lo
    close_pos = (float(row["close"]) - lo) / span if span > 0 else 0.5
    trs = []
    for j in range(max(1, len(hist) - 14), len(hist)):
        prev = hist[j - 1][4]                       # 前一 raw close，不混用 TR 价
        trs.append(max(hist[j][2], prev) - min(hist[j][3], prev))
    atr_pct = (sum(trs) / len(trs)) / last * 100 if trs and last else 0.0
    av = ctx["alt_day"].get(code)
    amap = {k: av[i] for i, k in enumerate(ctx["alt_cols"])} if av else {}
    fv = ctx["flow_day"].get(code) or {}
    amount_yuan = float(row.get("amount") or 0) * 1000
    r = {
        "code": code, "dist20": dist, "ma20_abs": abs(dist),
        "lnamt": math.log(max(a20, 1.0)), "vr": vr, "pct": float(row.get("pct_chg") or 0),
        "mom3": (last / closes[-4] - 1) * 100,
        "ret5": (last / closes[-6] - 1) * 100,
        "close_pos": close_pos, "turnover": float(row.get("turnover_rate") or 0),
        # 训练端 lncirc 用 circ_mv（万元）；与生产 excess_ridge 统一到同一单位。
        "lncirc": math.log(max(float(row.get("circ_mv") or 0), 1.0)),
        "gap": (float(row["open"]) / float(row["pre_close"]) - 1) * 100,
        "atr_pct": atr_pct, "idx_pct": ctx["idx_pct"],
        "regime_up": float(ctx["regime"] == "up"), "regime_down": float(ctx["regime"] == "down"),
        "pe_ttm": _num(amap.get("pe_ttm"), 0.0), "pb": _num(amap.get("pb"), 0.0),
        "tor_free": _num(amap.get("tor_free"), 0.0),
        "lg": _num(fv.get("lg"), 0.0), "elg": _num(fv.get("elg"), 0.0),
        "sm": _num(fv.get("sm"), 0.0), "lhb": _num(fv.get("lhb"), 0.0),
        "bt": _num(fv.get("bt"), 0.0),
        "amount_yuan": amount_yuan, "signal_date": day,
    }
    if not ctx["inst"]:
        return r
    # ── 机构化增量特征（全部 T 日及以前可得；缺失保留 NaN 交由训练折中位数填补）──
    r["win_rate"] = _num(amap.get("win_rate"))
    r["cost15_dev"] = _num(amap.get("cost15_dev"))
    r["cost85_dev"] = _num(amap.get("cost85_dev"))
    r["mf_net_ratio"] = _num(amap.get("mf_net")) / max(amount_yuan, 1.0)
    r["mf_lg_ratio"] = _num(amap.get("mf_lg")) / max(amount_yuan, 1.0)
    r["hot_rank"] = _num(amap.get("hot_rank"))
    f5 = ctx["flow_stats"].get(code)
    for j, key in enumerate(("lg", "elg", "sm")):
        r[key + "5"] = _num(f5[j]) if f5 else float("nan")
    r["lg10"] = _num(f5[3]) if f5 else float("nan")
    r["elg10"] = _num(f5[4]) if f5 else float("nan")
    r["sm10"] = _num(f5[5]) if f5 else float("nan")
    r["mf_vol"] = _num(f5[6]) if f5 else float("nan")
    r["lg_acc"] = (r["lg"] - r["lg5"]) if f5 else float("nan")
    r["has_lhb"] = float(bool(fv.get("lhb")))
    r["has_bt"] = float(bool(fv.get("bt")))
    fin = ctx["fin_row"].get(code)
    r["roe"] = _num(fin[1]) if fin else float("nan")
    np_ = _num(fin[2]) if fin else float("nan")
    ocf = _num(fin[3]) if fin else float("nan")
    r["ocf_to_np"] = (ocf / np_) if np_ and abs(np_) > 1 else float("nan")
    if fin:
        d0 = datetime.strptime(str(fin[0]), "%Y%m%d")
        d1 = datetime.strptime(day, "%Y%m%d")
        r["fin_age"] = float((d1 - d0).days)
    else:
        r["fin_age"] = float("nan")
    ev = ctx["event_recent"].get(code)
    r["fc_pct"] = _num(ev[2]) if ev else float("nan")
    r["event_age"] = float(ctx["k"] - ev[0]) if ev else float("nan")
    r["rel5"] = r["ret5"] - ctx["idx5"]
    r["ind_rel"] = r["pct"] - ctx["ind_med"].get(
        ctx["meta"]["stocks"].get(code, {}).get("industry", "未知"), r["pct"])
    r["breadth"] = ctx["breadth"]
    r["lu_ratio"] = ctx["lu_ratio"]
    _info = ctx["meta"]["stocks"].get(code, {}) or {}
    r["ind"] = _info.get("industry", "未知")
    r["name"] = _info.get("name", "")
    rc = RC_MAP.get(code, {}).get(str(day), {})
    r["rc_cov_30"] = rc.get("rc_cov_30", float("nan"))
    r["rc_org_30"] = rc.get("rc_org_30", float("nan"))
    r["rc_eps_rev_90"] = rc.get("rc_eps_rev_90", float("nan"))
    r["rc_buy_30"] = rc.get("rc_buy_30", float("nan"))
    _day = str(day)
    for _k, _df in FL_MAP.items():
        try:
            r[f"lab_{_k}"] = float(_df.at[_day, code])
        except (KeyError, ValueError):
            r[f"lab_{_k}"] = float("nan")
    r["mom5"] = (closes[-1] / closes[-6] - 1) * 100
    r["mom10"] = (closes[-1] / closes[-11] - 1) * 100 if len(closes) >= 11 else float("nan")
    r["mom20"] = (closes[-1] / closes[-21] - 1) * 100 if len(closes) >= 21 else float("nan")
    rets20 = [closes[j] / closes[j - 1] - 1 for j in range(len(closes) - 20, len(closes))]
    r["vol20"] = statistics.stdev(rets20) * 100 if len(rets20) > 1 else float("nan")
    gains = sum(max(closes[j] - closes[j - 1], 0) for j in range(len(closes) - 14, len(closes)))
    losses = sum(max(closes[j - 1] - closes[j], 0) for j in range(len(closes) - 14, len(closes)))
    r["rsi14"] = 100 * gains / (gains + losses) if (gains + losses) else 50.0
    r["amt_ratio"] = a5 / a20 if a20 else float("nan")
    r["close_pos"] = close_pos
    r["hl_range"] = (hi - lo) / last * 100 if last else float("nan")
    r["upper_shadow"] = (hi - float(row["close"])) / last * 100 if last else float("nan")
    fs = ctx["flow_stats"].get(code)
    for i, k in enumerate(("lg10", "elg10", "sm10", "mf_vol")):
        r[k] = float(fs[3 + i]) if fs else float("nan")
    srow = ctx.get("tech_row")
    ci = ctx["tech_code"].get(code) if srow is not None else None
    for k, c in enumerate(SF_COLS):
        r["sf_" + c] = _num(srow[ci][k]) if (srow is not None and ci is not None) else float("nan")
    fr = ctx["fina_row"].get(code)
    for i, c in enumerate(FIN_COLS):
        v = fr[i + 1] if fr else None
        r["fin_" + c] = _num(v) if v is not None else float("nan")
    fv = ctx["fc_row"].get(code)
    r["fc_mid"] = _num(fv[2]) if fv else float("nan")
    if fv:
        r["fc_age"] = float((datetime.strptime(day, "%Y%m%d")
                             - datetime.strptime(str(fv[0]), "%Y%m%d")).days)
    else:
        r["fc_age"] = float("nan")
    return r


def _build(days, mkt, lims, meta, aux, idxmap, regime, features, inst,
           universe="theme", max_candidates=0):
    """每日滚动构造全市场候选和复权标签。"""
    history = defaultdict(list)
    tr = {}
    out = {}
    alt, flow = aux["alt"], aux["flow"]
    alt_rows, alt_cols = alt["rows"], alt["cols"]
    events, fin = aux["events"], aux["fin"]
    fin_dates = {c: [str(x[0]) for x in v] for c, v in fin.items()}
    flow_hist = defaultdict(lambda: deque(maxlen=10))
    event_recent = {}
    tech = aux.get("tech") or {}
    tech_dates = {str(d): i for i, d in enumerate(tech.get("dates") or [])}
    tech_codes = {str(c): i for i, c in enumerate(tech.get("codes") or [])}
    fina_rows = (aux.get("fina") or {}).get("rows") or {}
    fc_rows = (aux.get("fc") or {}).get("rows") or {}
    fina_dates = {c: [str(x[0]) for x in v] for c, v in fina_rows.items()}
    fc_dates = {c: [str(x[0]) for x in v] for c, v in fc_rows.items()}
    idx_close = [float(idxmap[d]["close"]) if d in idxmap else float("nan") for d in days]
    for k, day in enumerate(days):
        q = mkt.get(day) or {}
        # 先更新所有股票的 TR 链（含不满足候选的股票，避免后来上市断链）
        for code, row in q.items():
            if not valid_bar(row):
                continue
            prev = tr.get(code, float(row["pre_close"]))
            cur = prev * float(row["close"]) / float(row["pre_close"])
            tr[code] = cur
            history[code].append((float(row.get("amount") or 0), cur,
                                  float(row["high"]), float(row["low"]),
                                  float(row["close"])))
            if len(history[code]) > 80:
                history[code] = history[code][-80:]
        # 资金流 5 日滚动（当日 T 收盘后可得，用于 T+1 开盘决策）
        for code, fv in (flow.get(day) or {}).items():
            flow_hist[code].append((_safe_flow(fv.get("lg")), _safe_flow(fv.get("elg")),
                                    _safe_flow(fv.get("sm"))))
        for code, ev in (events.get(day) or {}).items():
            event_recent[code] = (k, day, (ev or {}).get("fc_pct"), (ev or {}).get("fc_type"))
        if k + 3 >= len(days):
            continue
        ib1, ib2 = idxmap.get(days[k + 1]), idxmap.get(days[k + 3])
        if ib1 is None or ib2 is None:
            continue
        idx_ret = float(ib2["open"]) / float(ib1["open"]) - 1
        vol_ratio = float("nan")
        if k >= 120:
            r20 = [idx_close[j] / idx_close[j - 1] - 1 for j in range(k - 19, k + 1)]
            r120 = [idx_close[j] / idx_close[j - 1] - 1 for j in range(k - 119, k + 1)]
            if len(r20) > 1 and len(r120) > 1:
                s20 = statistics.stdev(r20)
                s120 = statistics.stdev(r120)
                if s120 > 0:
                    vol_ratio = s20 / s120
        ib_1 = idxmap.get(days[k + 2]) if k + 2 < len(days) else None
        ib_5 = idxmap.get(days[k + 5]) if k + 5 < len(days) else None
        idx_ret1 = (float(ib_1["open"]) / float(ib1["open"]) - 1) if ib_1 is not None else None
        idx_ret5 = (float(ib_5["open"]) / float(ib1["open"]) - 1) if ib_5 is not None else None
        idx_t = idxmap.get(day)
        if idx_t is None:
            continue
        ib5 = idxmap.get(days[k - 5]) if k >= 5 else None
        idx5 = ((float(idx_t["close"]) / float(ib5["close"]) - 1) * 100) if ib5 is not None else 0.0
        # 行业当日中位数（横截面中性化）；breadth 用全体有效 bar
        by_ind = defaultdict(list)
        ups = tot = 0
        for code, row in q.items():
            if not valid_bar(row):
                continue
            pct = float(row.get("pct_chg") or 0)
            ups += int(pct > 0); tot += 1
            ind = meta["stocks"].get(code, {}).get("industry", "未知")
            by_ind[ind].append(pct)
        ind_med = {a: statistics.median(v) for a, v in by_ind.items() if v}
        breadth = ups / tot if tot else 0.5
        lu_ratio = len(lims.get(day) or ()) / max(tot, 1)
        fin_row = {}
        for code in q:
            ds = fin_dates.get(code)
            if not ds:
                continue
            j = bisect.bisect_right(ds, day) - 1
            if j >= 0:
                fin_row[code] = fin[code][j]
        flow_stats = {}
        for c, v in flow_hist.items():
            if len(v) < 5:
                continue
            lg5, elg5, sm5 = (statistics.fmean(x[i] for x in list(v)[-5:]) for i in range(3))
            if len(v) >= 10:
                lg10, elg10, sm10 = (statistics.fmean(x[i] for x in v) for i in range(3))
            else:
                lg10 = elg10 = sm10 = float("nan")
            vals = [x[0] for x in v]
            mf_vol = statistics.stdev(vals) if len(vals) > 1 else float("nan")
            flow_stats[c] = (lg5, elg5, sm5, lg10, elg10, sm10, mf_vol)
        fina_row, fc_row = {}, {}
        for code in q:
            ds = fina_dates.get(code)
            if ds:
                j = bisect.bisect_right(ds, day) - 1
                if j >= 0:
                    fina_row[code] = fina_rows[code][j]
            ds2 = fc_dates.get(code)
            if ds2:
                j2 = bisect.bisect_right(ds2, day) - 1
                if j2 >= 0:
                    fc_row[code] = fc_rows[code][j2]
        ctx = {"inst": inst, "alt_day": alt_rows.get(day) or {}, "alt_cols": alt_cols,
               "flow_day": flow.get(day) or {}, "flow_stats": flow_stats,
               "fin_row": fin_row,
               "event_recent": {c: v for c, v in event_recent.items() if k - v[0] <= 20},
               "idx_pct": float(idx_t.get("pct_chg") or 0), "idx5": idx5,
               "regime": regime.get(day), "ind_med": ind_med, "breadth": breadth,
               "lu_ratio": lu_ratio, "meta": meta, "k": k,
               "tech_row": (tech["mat"][tech_dates[day]]
                            if (tech and day in tech_dates) else None),
               "tech_code": tech_codes, "fina_row": fina_row, "fc_row": fc_row}
        # 两阶段：先做基础过滤并收集，再按成交额截断（全市场模式），避免先算特征再丢弃
        cand = []
        for code, row in q.items():
            info = meta["stocks"].get(code)
            if not info or not row:
                continue
            if info["list"] > days[max(0, k - 60)] or info["delist"] <= day:
                continue
            if _is_st(meta, code, day) or code in (lims.get(day) or set()):
                continue
            h = history.get(code) or []
            if len(h) < 21:
                continue
            amounts = [x[0] for x in h]
            closes = [x[1] for x in h]
            if universe == "theme" and B.TX.la_check(
                    float(row.get("pct_chg") or 0),
                    float(row.get("circ_mv") or 0) / 1e4,
                    float(row.get("amount") or 0) / 1e5,
                    float(row.get("turnover_rate") or 0), amounts, closes, len(h) - 1):
                continue
            if universe == "all" and float(row.get("amount") or 0) / 1e5 < 0.5:
                continue  # 全市场模式下要求成交额 ≥ 5000 万
            cand.append((float(row.get("amount") or 0), code, row, h))
        if max_candidates > 0 and len(cand) > max_candidates:
            cand.sort(key=lambda x: -x[0])
            cand = cand[:max_candidates]
        rows = []
        for _amt, code, row, h in cand:
            r = _features_one(code, day, row, h, ctx)
            if not r:
                continue
            # 公司行动桥接的 T+1 开盘→T+3 开盘总收益（与撮合器同源）
            stock_ret = open_to_open_tr(mkt, days, code, k, 3)
            if stock_ret is None:
                continue
            r["stock_ret"] = stock_ret
            r["excess"] = stock_ret - idx_ret
            r["vol_ratio"] = vol_ratio
            sr1 = open_to_open_tr(mkt, days, code, k, 1)
            sr5 = open_to_open_tr(mkt, days, code, k, 5)
            r["excess_1"] = (sr1 - idx_ret1) if (sr1 is not None and idx_ret1 is not None) else None
            r["excess_5"] = (sr5 - idx_ret5) if (sr5 is not None and idx_ret5 is not None) else None
            rows.append(r)
        if rows:
            c3 = _c_all3([{"code": r["code"], "ma20": r["ma20_abs"],
                           "amt": math.exp(r["lnamt"]), "vr": r["vr"]} for r in rows])
            ranks = {x["code"]: i / max(len(rows) - 1, 1) for i, x in enumerate(c3)}
            for r in rows:
                r["c3_rank"] = ranks[r["code"]]
            out[k] = rows
        if k % 100 == 0:
            print(f"[panel] {day} 累计 {len(out)} 个信号日", flush=True)
    return out


def _safe_flow(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _daily_ic_one(rows_k, score_vec):
    """单日横截面 Spearman；样本不足或常数向量返回 0。"""
    import numpy as np
    from scipy.stats import spearmanr
    pair = [(s, r["excess"]) for s, r in zip(score_vec, rows_k)
            if np.isfinite(s) and r["excess"] is not None and r["excess"] == r["excess"]]
    if len(pair) < 5:
        return 0.0
    c = spearmanr([a for a, _ in pair], [b for _, b in pair]).correlation
    return float(c) if c is not None and np.isfinite(c) else 0.0


_RC_FIELDS = ("rc_cov_30", "rc_org_30", "rc_eps_rev_90", "rc_buy_30")
_HETERO = False  # True 时 Ridge 用全特征、树模型剔除 rc 因子（异构特征集）
_MAIN_ONLY = False  # True 时只允许主板（600/601/603/605/000/001/002/003），排除科创/创业/北交/ST
_MAIN_PREFIX = ("600", "601", "603", "605", "000", "001", "002", "003")


def _is_main(r) -> bool:
    c = str(r.get("code", "")).split(".")[0]
    if len(c) != 6 or not c.startswith(_MAIN_PREFIX):
        return False
    return "ST" not in str(r.get("name", "")).upper()


def _rank_rc(rows):
    """按交易日做横截面 rank 归一化（0~1），缺失填 0.5；抑制极端值对树模型的干扰。"""
    for k in rows:
        rr = rows[k]
        for f in _RC_FIELDS:
            vals = sorted(v for v in (r.get(f) for r in rr)
                          if isinstance(v, (int, float)) and v == v)
            if len(vals) < 5:
                for r in rr:
                    r[f] = 0.5
                continue
            n = len(vals)
            for r in rr:
                v = r.get(f)
                ok = isinstance(v, (int, float)) and v == v
                r[f] = (sum(1 for x in vals if x <= v) / n) if ok else 0.5


_RP_W = {"ret60": 0.22, "std5_indrel": 0.39, "turn5_indrel": 0.39}


def _rp_score(rows):
    """机构式因子合成：板块内选代表因子，板块间按 ICIR 风险平价加权（取负号）。"""
    for k, rr in rows.items():
        for r in rr:
            r["rp_score"] = 0.0
        for f, w in _RP_W.items():
            vals = []
            for r in rr:
                v = r.get(f"lab_{f}")
                if isinstance(v, (int, float)) and v == v:
                    vals.append(-v)
            if len(vals) < 5:
                for r in rr:
                    r["rp_score"] += w * 0.5
                continue
            s = sorted(vals)
            n = len(s)
            for r in rr:
                v = r.get(f"lab_{f}")
                if isinstance(v, (int, float)) and v == v:
                    r["rp_score"] += w * (sum(1 for x in s if x <= -v) / n)
                else:
                    r["rp_score"] += w * 0.5


def _label(r, mode="3"):
    """训练标签：3=只用 T+3；blend=1/3/5 日加权平滑（缺失时按可用权重归一）。"""
    if mode != "blend":
        return r["excess"]
    parts = [(0.4, r.get("excess_1")), (0.4, r["excess"]), (0.2, r.get("excess_5"))]
    num = sum(w * v for w, v in parts if v is not None and v == v)
    den = sum(w for w, v in parts if v is not None and v == v)
    return num / den if den else r["excess"]


_IND_NEUTRAL = False  # True 时按行业内分数 demean 后再选 Top1


_VOL_GATE = 0.0  # >0 时，指数 20/120 波动率比超过该值则当日空仓


_RISK_PENALTY = 0.0  # 由 --risk-penalty 设置；排序 = score - λ × 波动率分位


_SIGNAL_NEUTRAL = False  # True 时对 alpha 分数做行业+规模回归残差
_TOP_N = 1     # 每日持仓只数（机构式多持仓）
_IND_CAP = 0   # 每个行业最多选几只；0=不限


_POOL = None  # {day_index: set(codes)}：只在这些候选里选（A 的题材池）
_QUAL_MAP = {}
_QUAL_GATE = False


def _load_quality():
    p = ROOT / "artifacts" / "workers" / "quality_scores.pkl"
    if not p.exists():
        return {}
    try:
        import pickle as _pk
        return _pk.loads(p.read_bytes())
    except Exception as e:  # noqa: BLE001
        print(f"[quality] 加载失败：{e}", file=sys.stderr)
        return {}


def _signals(rows, keys, scores=None, baseline=False, skip_range=False, risk_penalty=None,
             pool=None):
    sig = {}
    for k in keys:
        rr = rows[k]
        if skip_range and not rr[0]["regime_up"] and not rr[0]["regime_down"]:
            continue
        if _VOL_GATE > 0:
            vr = rr[0].get("vol_ratio", float("nan"))
            if vr == vr and vr > _VOL_GATE:
                continue
        if baseline:
            ranked = _c_all3([{"code": r["code"], "ma20": r["ma20_abs"],
                               "amt": math.exp(r["lnamt"]), "vr": r["vr"]} for r in rr])
            idx_of = {r["code"]: i for i, r in enumerate(rr)}
            order = [idx_of[x["code"]] for x in ranked if x["code"] in idx_of]
        else:
            base_scores = list(scores[k])
            if _SIGNAL_NEUTRAL:
                import numpy as _np
                n0 = len(rr)
                inds = sorted({r.get("ind", "未知") for r in rr})
                pos = {a: i for i, a in enumerate(inds)}
                X = _np.zeros((n0, len(inds) + 2))
                for i, r in enumerate(rr):
                    X[i, pos[r.get("ind", "未知")]] = 1.0
                    X[i, -2] = r.get("lnamt", 0.0)
                    X[i, -1] = 1.0
                yv = _np.asarray(base_scores, dtype=float)
                beta, *_ = _np.linalg.lstsq(X, yv, rcond=None)
                base_scores = list(yv - X @ beta)
            if _IND_NEUTRAL:
                by_ind = defaultdict(list)
                for i, r in enumerate(rr):
                    by_ind[r.get("ind", "未知")].append(base_scores[i])
                med = {a: statistics.median(v) for a, v in by_ind.items() if v}
                base_scores = [base_scores[i] - med.get(rr[i].get("ind", "未知"), 0.0)
                               for i in range(len(rr))]
            rp = _RISK_PENALTY if risk_penalty is None else risk_penalty
            if rp > 0:
                vols = [r["vol20"] for r in rr]
                n = len(vols)
                vrank = [0.5 if v != v else sum(1 for x in vols if x == x and x <= v) / n
                         for v in vols]
                order = sorted(range(len(rr)), key=lambda i: -(base_scores[i] - rp * vrank[i]))
            else:
                order = sorted(range(len(rr)), key=lambda i: -base_scores[i])
        picked, cnt = [], defaultdict(int)
        main_pool = [i for i in order if _is_main(rr[i])] if _MAIN_ONLY else []
        scan = main_pool if main_pool else order
        if pool is not None:
            allowed = pool.get(k, set())
            scan = [i for i in scan if rr[i]["code"] in allowed]
            if not scan:
                continue
        if _QUAL_GATE and _QUAL_MAP:
            _day = rr[0].get("signal_date")
            _qs = {rr[i]["code"]: _QUAL_MAP.get(rr[i]["code"], {}).get(_day)
                   for i in scan}
            _vals = sorted(v for v in _qs.values() if v is not None)
            if len(_vals) >= 5:
                _thr = _vals[int(len(_vals) * 0.6)]
                scan = [i for i in scan if (_qs.get(rr[i]["code"]) or -1) >= _thr]
                if not scan:
                    continue
        for i in scan:
            r = rr[i]
            ind = r.get("ind", "未知")
            if _IND_CAP and cnt[ind] >= _IND_CAP:
                continue
            cnt[ind] += 1
            picked.append(r)
            if len(picked) >= max(1, _TOP_N):
                break
        sig[k] = [{"code": r["code"], "theme": r.get("ind", "全市场PIT"),
                   "signal_date": r["signal_date"], "amount_yuan": r["amount_yuan"]}
                  for r in picked]
    return sig


def _report(name, days, mkt, sig, rows):
    # 全市场共用一个 theme 标签；per_theme=3 才能与 H3 的 3 个并发仓位一致，
    # 否则会被误限为全市场同时只持有 1 只。
    out = simulate(days, mkt, sig, ShortConfig(
        hold_days=3, capital=1_000_000,
        max_positions=max(3, _TOP_N * 3),
        per_theme=max(1, _IND_CAP or 3)))
    ex = []
    for k, ss in sig.items():
        code = ss[0]["code"]
        ex.extend(r["excess"] for r in rows[k] if r["code"] == code)
    return {"name": name, "n": out["n_trades"], "n_signals": len(sig),
            "win": out["win_pct"], "mean": out["mean_trade_pct"],
            "total": out["return_pct"], "mdd": out["max_drawdown_pct"],
            "excess": statistics.fmean(ex) * 100 if ex else None,
            "unresolved": out.get("unresolved_positions"),
            "rejects": out.get("rejects") or {}}


def _benchmark(name, days, keys, idxmap):
    ds = [days[k] for k in keys]
    if not ds:
        return {"name": name, "total": None}
    a, b = idxmap.get(ds[0]), idxmap.get(ds[-1])
    bh = ((float(b["close"]) / float(a["close"]) - 1) * 100) if a is not None and b is not None else None
    h3 = []
    for k in keys:
        i1, i3 = idxmap.get(days[k + 1]), idxmap.get(days[k + 3])
        if i1 is not None and i3 is not None and float(i1["open"]) > 0:
            h3.append(float(i3["open"]) / float(i1["open"]) - 1)
    return {"name": name, "total": round(bh, 2) if bh is not None else None,
            "h3_mean": round(statistics.fmean(h3) * 100, 3) if h3 else None,
            "span": [ds[0], ds[-1]]}


def _daily_ic(rows, keys, scores):
    """逐日横截面 Spearman IC 均值：衡量排序能力，不等同于收益。"""
    try:
        from scipy.stats import spearmanr
    except ImportError:
        return None
    vals = []
    for k in keys:
        pred = scores.get(k)
        if pred is None or len(rows[k]) < 5:
            continue
        real = [r["excess"] for r in rows[k]]
        c = spearmanr(list(pred), real).correlation
        if c is not None and math.isfinite(c):
            vals.append(c)
    return round(statistics.fmean(vals), 4) if vals else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--feature-set", choices=("base", "inst", "inst_tech", "inst_fin", "all"), default="inst")
    ap.add_argument("--purge-days", type=int, default=3,
                    help="训练标签用到 T+3，折边界必须 purge；0=旧口径（仅用于量化泄漏代价）")
    ap.add_argument("--embargo-days", type=int, default=3,
                    help="测试期前再剔除的交易日数；0=不做（仅 purge）")
    ap.add_argument("--quality-gate", action="store_true",
                    help="按 Piotroski 质量分当日横截面 top 40% 过滤候选")
    ap.add_argument("--pool-plan", action="store_true",
                    help="只选 A 的题材池候选（A 池 + B 排序）")
    ap.add_argument("--main-only", action="store_true",
                    help="实盘口径：只选 A 股主板，排除科创/创业/北交/ST（训练仍全市场）")
    ap.add_argument("--hetero", action="store_true",
                    help="异构特征集：Ridge 用全维、树模型剔除 rc 因子")
    ap.add_argument("--ridge-only", action="store_true",
                    help="只训练 Ridge，融合退化为 Ridge 单模型")
    ap.add_argument("--no-rc-rank", action="store_true",
                    help="关闭 rc 因子的横截面 rank（默认开启）")
    ap.add_argument("--signal-neutral", action="store_true",
                    help="对 alpha 分数做行业 + ln(成交额) 回归取残差（信号中性化）")
    ap.add_argument("--top-n", type=int, default=1,
                    help="每日持仓只数；1=现状，5=机构式多持仓")
    ap.add_argument("--ind-cap", type=int, default=0,
                    help="每个行业最多选几只；0=不限，2=行业上限 2")
    ap.add_argument("--industry-neutral", action="store_true",
                    help="按行业内分数 demean 后再选 Top1（行业中性）")
    ap.add_argument("--vol-gate", type=float, default=0.0,
                    help="regime overlay：指数 20/120 日波动率比 > 该值时当日空仓；0=不启用")
    ap.add_argument("--label", choices=("3", "blend"), default="3",
                    help="3=只用 T+3 标签（现状）；blend=0.4×T+1 + 0.4×T+3 + 0.2×T+5")
    ap.add_argument("--risk-penalty", type=float, default=0.0,
                    help="波动率惩罚系数：排序 = score − λ × vol20 分位；0=不惩罚")
    ap.add_argument("--fusion", choices=("equal", "ic", "ic_daily"), default="equal",
                    help="equal=三模型 rank 等权（默认，3 折下更稳）；ic=按上一折 IC 加权")
    ap.add_argument("--screen", choices=("strict", "relaxed"), default="strict",
                    help="strict=线上低吸 7 条规则；relaxed=放宽涨幅/流通/成交/量比/换手/距MA20")
    ap.add_argument("--universe", choices=("theme", "all"), default="theme",
                    help="theme=低吸候选（现状）；all=每日全市场按成交额取前 N 只")
    ap.add_argument("--max-candidates", type=int, default=800,
                    help="universe=all 时每日最多打分只数（0=不限）")
    ap.add_argument("--window-years", type=int, default=0,
                    help="滚动训练窗口年数；0=expanding（现状），2=只用最近 2 年")
    ap.add_argument("--half-life", type=float, default=0,
                    help="样本时间衰减半衰期（交易日）；0=不加权，240≈1 年")
    ap.add_argument("--train-stride", type=int, default=3,
                    help="训练信号日抽样步长；默认 3（每 3 天取 1 天），去掉 T+3 标签重叠")
    ap.add_argument("--save-model", default=None)
    a = ap.parse_args()
    stride = max(1, a.train_stride)
    features = (FEATURES_BASE if a.feature_set == "base"
                else FEATURES_TECH if a.feature_set == "inst_tech"
                else FEATURES_FIN if a.feature_set == "inst_fin"
                else FEATURES_ALL if a.feature_set == "all" else FEATURES)
    inst = a.feature_set != "base"
    end, _ = B.resolve_trade_date(a.end)
    if not a.start:
        caches = sorted(CACHE.glob("marketx_*.pkl"), key=lambda f: f.stem.split("_")[1])
        a.start = caches[0].stem.split("_")[1] if caches else "20240102"
    global _RISK_PENALTY, _VOL_GATE, _IND_NEUTRAL, _TOP_N, _IND_CAP, _SIGNAL_NEUTRAL, _HETERO, _MAIN_ONLY
    _RISK_PENALTY = max(0.0, a.risk_penalty)
    _VOL_GATE = max(0.0, a.vol_gate)
    _IND_NEUTRAL = bool(a.industry_neutral)
    _SIGNAL_NEUTRAL = bool(a.signal_neutral)
    _HETERO = bool(a.hetero)
    _MAIN_ONLY = bool(a.main_only)
    _TOP_N = max(1, a.top_n)
    _IND_CAP = max(0, a.ind_cap)
    if a.screen == "relaxed":
        # 仅在本研究进程内放宽，不改线上 low_absorb.py 的阈值
        B.TX.LA_MAX_ABS_PCT_LO, B.TX.LA_MAX_ABS_PCT_HI = -3.0, 9.0
        B.TX.LA_MIN_CIRC_YI, B.TX.LA_MIN_AMT_YI = 20.0, 1.0
        B.TX.LA_VOL_RATIO = 1.1
        B.TX.LA_TOR_LO, B.TX.LA_TOR_HI = 1.5, 18.0
        B.TX.LA_DIST_MA20 = -5.0
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    global _POOL, _QUAL_MAP, _QUAL_GATE
    _QUAL_GATE = bool(a.quality_gate)
    if _QUAL_GATE:
        _QUAL_MAP = _load_quality()
        print(f"[quality] 质量分 {len(_QUAL_MAP)} 只", flush=True)
    if getattr(a, "pool_plan", False):
        import pickle as _pk
        _plan = _pk.loads((ROOT / "data" / "backtest" / "cache" /
                           "plan_g_3.5_4.0_pt1.pkl").read_bytes())["plan"]
        _a_days = [d for d in days if d >= "20240102"]
        _idx = {d: i for i, d in enumerate(days)}
        _POOL = {}
        for _i, _rows in _plan.items():
            if _i < len(_a_days):
                _POOL[_idx[_a_days[_i]]] = {r["code"] for r in _rows}
        print(f"[pool] A 题材池 {len(_POOL)} 天 / "
              f"{sum(len(v) for v in _POOL.values())} 条候选", flush=True)

    meta = _meta(pro)
    aux = _load_aux()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxmap = {str(r["trade_date"]): r for _, r in idx.iterrows()}
    regime = B.TX.market_regime(pro, days)
    rows = _build(days, mkt, lims, meta, aux, idxmap, regime, features, inst,
                  universe=a.universe, max_candidates=a.max_candidates)
    if not a.no_rc_rank:
        _rank_rc(rows)
    _rp_score(rows)
    print(f"PIT 研究集：{len(rows)} 日 / {sum(len(v) for v in rows.values())} 候选"
          f" / {len(features)} 特征（{a.feature_set}）", flush=True)

    import numpy as np
    from lightgbm import LGBMRegressor
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    folds = [("2025H1", "20241231", "20250101", "20250630"),
             ("2025H2", "20250630", "20250701", "20251231"),
             ("2026", "20251231", "20260101", "20261231")]
    names = ("c_all3", "ridge", "lgbm", "hgb", "ens")
    scores = {n: {} for n in ("ridge", "lgbm", "hgb", "ens")}
    # 机构做法：融合权重按上一折的样本外 IC 滚动更新，而不是固定等权
    ic_hist = {"ridge": [], "lgbm": [], "hgb": []}
    keys = {n: [] for n in names}
    ic = {}
    pdays = max(0, a.purge_days)
    def _minus_years(ds: str, n: int) -> str:
        from datetime import datetime as _dt
        d = _dt.strptime(ds, "%Y%m%d")
        return d.replace(year=d.year - n).strftime("%Y%m%d")

    for fname, tr_end, te_start, te_end in folds:
        # purge：训练信号的 T+3 必须严格早于测试首日，否则标签已用到测试期价格。
        ws = _minus_years(te_start, a.window_years) if a.window_years > 0 else None
        test = [k for k in rows if te_start <= days[k] <= te_end]
        te_idx = min(test) if test else 0
        # embargo：测试期开始前再剔除 N 个交易日，防止标签/特征跨边界渗漏
        train = [k for k in rows if days[k] <= tr_end
                 and (pdays == 0 or days[min(k + pdays, len(days) - 1)] < te_start)
                 and (a.embargo_days <= 0 or k + pdays <= te_idx - a.embargo_days)
                 and (ws is None or days[k] >= ws)
                 and (stride <= 1 or k % stride == 0)]
        if len(train) < 50 or not test:
            continue
        Xall = np.asarray([[r[f] for f in features] for k in train for r in rows[k]], dtype=float)
        y = np.asarray([_label(r, a.label) for k in train for r in rows[k]], dtype=float)
        # 全 NaN 列直接丢弃，避免 SimpleImputer 在预测期改变列数。
        usable = [j for j in range(Xall.shape[1]) if np.isfinite(Xall[:, j]).any()]
        cols = [features[j] for j in usable]
        Xtr = Xall[:, usable]
        models = {
            "ridge": make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                                   Ridge(alpha=100.0)),
            "lgbm": LGBMRegressor(n_estimators=100, learning_rate=0.03, num_leaves=15,
                                  min_child_samples=100, reg_lambda=10.0, random_state=7,
                                  n_jobs=2, verbosity=-1),
            "hgb": HistGradientBoostingRegressor(max_iter=120, learning_rate=0.04,
                                                 max_leaf_nodes=15, min_samples_leaf=100,
                                                 l2_regularization=10.0, random_state=7),
        }
        if a.ridge_only:
            models = {"ridge": models["ridge"]}
        # 时间衰减：越接近训练期末尾权重越高（机构常用，regime 变化时更明显）
        if a.half_life > 0:
            k_tr_max = max(train)
            w = np.asarray([0.5 ** ((k_tr_max - k) / a.half_life)
                            for k in train for _ in rows[k]], dtype=float)
        else:
            w = None
        tree_usable = [j for j in usable if features[j] not in _RC_FIELDS]
        for name, model in models.items():
            if name == "ridge":
                model.fit(Xtr, y, ridge__sample_weight=w)
                pred_cols = usable
            elif _HETERO:
                model.fit(Xall[:, tree_usable], y, sample_weight=w)
                pred_cols = tree_usable
            else:
                model.fit(Xall, y, sample_weight=w)
                pred_cols = list(range(len(features)))
            for k in test:
                X = np.asarray([[r[f] for f in features] for r in rows[k]], dtype=float)
                scores[name][k] = model.predict(X[:, pred_cols])
        # 三模型横截面 rank 融合：权重 = 上一折 IC（负 IC 截断为 0.01，首折等权）
        if a.ridge_only:
            for k in test:
                scores["ens"][k] = scores["ridge"][k]
        elif a.fusion == "ic_daily":
            # 日频滚动 IC：用 k-3 之前已实现的 IC（滞后 3 日，避免用到 T+3 标签）
            buf = {m: deque(maxlen=20) for m in ("ridge", "lgbm", "hgb")}
            pending = []
            for k in sorted(test):
                ready = [x for x in pending if x[0] <= k - 3]
                for _kk, ics in ready:
                    for m in buf:
                        buf[m].append(ics[m])
                pending = [x for x in pending if x[0] > k - 3]
                if len(buf["ridge"]) >= 5:
                    wts = {m: max(0.01, statistics.fmean(buf[m])) for m in buf}
                else:
                    wts = {"ridge": 1.0, "lgbm": 1.0, "hgb": 1.0}
                acc, tot_w = None, 0.0
                for m, wt in wts.items():
                    arr = np.asarray(scores[m][k], dtype=float)
                    order = np.argsort(np.argsort(arr))
                    rk = order / (len(arr) - 1) if len(arr) > 1 else np.full(len(arr), 0.5)
                    acc = rk * wt if acc is None else acc + rk * wt
                    tot_w += wt
                scores["ens"][k] = acc / tot_w
                pending.append((k, {m: _daily_ic_one(rows[k], scores[m][k])
                                    for m in ("ridge", "lgbm", "hgb")}))
        else:
            if a.fusion == "ic" and ic_hist["ridge"]:
                wts = {m: max(0.01, statistics.fmean(ic_hist[m][-2:])) for m in ic_hist}
            else:
                wts = {"ridge": 1.0, "lgbm": 1.0, "hgb": 1.0}
            for k in test:
                acc, tot_w = None, 0.0
                for m, wt in wts.items():
                    arr = np.asarray(scores[m][k], dtype=float)
                    order = np.argsort(np.argsort(arr))
                    rk = order / (len(arr) - 1) if len(arr) > 1 else np.full(len(arr), 0.5)
                    acc = rk * wt if acc is None else acc + rk * wt
                    tot_w += wt
                scores["ens"][k] = acc / tot_w
        for name in names:
            keys[name].extend(test)
        for name in models:
            ic[f"{name}@{fname}"] = _daily_ic(rows, test, scores[name])
            ic_hist[name].append(max(0.0, ic[f"{name}@{fname}"]))
        print(f"[fold] {fname} train_candidates={len(y)} test_days={len(test)} "
              f"usable_features={len(cols)}/{len(features)}", flush=True)
        if inst:
            cov = {f: round(float(np.isfinite(Xall[:, j]).mean()), 3)
                   for j, f in enumerate(features) if j >= len(FEATURES_BASE)}
            print(f"[coverage] {fname} 增量特征覆盖率 {cov}", flush=True)

    reports = []
    _ALL_SIG = {}
    for name in names:
        for skip in (False, True):
            sig = _signals(rows, keys[name], scores.get(name), baseline=(name == "c_all3"),
                           skip_range=skip, pool=_POOL if name == "ens" else None)
            if name == "ens" and skip:
                _dump = {int(k): [{"code": s["code"], "theme": s.get("theme", "")}
                                  for s in v] for k, v in sig.items()}
                (ROOT / "artifacts" / "b_signals.json").write_text(
                    json.dumps(_dump, ensure_ascii=False), encoding="utf-8")
            reports.append(_report(name + ("+noRange" if skip else ""), days, mkt, sig, rows))
        for fname, tr_end, te_start, te_end in folds:
            kk = [k for k in keys[name] if te_start <= days[k] <= te_end]
            sig = _signals(rows, kk, scores.get(name), baseline=(name == "c_all3"),
                           skip_range=True)
            if name == "ens":
                _sig_full = _signals(rows, kk, scores.get(name),
                                     baseline=(name == "c_all3"), skip_range=False)
                for _k, _v in _sig_full.items():
                    _ALL_SIG[int(_k)] = [{"code": s["code"], "theme": s.get("theme", "")}
                                         for s in _v]
            reports.append(_report(f"{name}+noRange@{fname}", days, mkt, sig, rows))
    (ROOT / "artifacts" / "b_signals_all.json").write_text(
        json.dumps(_ALL_SIG, ensure_ascii=False), encoding="utf-8")
    benchmarks = [_benchmark(f"上证@{fname}", days,
                             [k for k in keys["c_all3"] if te_start <= days[k] <= te_end], idxmap)
                  for fname, tr_end, te_start, te_end in folds]
    benchmarks.append(_benchmark("上证@全样本外", days, keys["c_all3"], idxmap))
    print(f"\n{'方案':24s}{'笔数':>6s}{'胜率':>8s}{'均笔净':>9s}{'累计净':>10s}{'回撤':>9s}{'超额':>9s}")
    for r in reports:
        print(f"{r['name']:24s}{r['n']:>6d}{(r['win'] or 0):>7.1f}%{(r['mean'] or 0):>+8.2f}%"
              f"{r['total']:>+9.1f}%{-r['mdd']:>+8.1f}%{(r['excess'] or 0):>+8.2f}%")
    print("\n[IC] 逐日横截面 Spearman（预测 vs 实际超额）：" + json.dumps(ic, ensure_ascii=False))
    print("[基准] " + json.dumps(benchmarks, ensure_ascii=False))
    sig0 = _signals(rows, keys["c_all3"], baseline=True)
    r0 = _report("c_all3(诊断)", days, mkt, sig0, rows)
    print(f"[c_all3@同口径] 笔数={r0['n']} 胜率={(r0['win'] or 0):.1f}% "
          f"累计={r0['total']:+.1f}% 回撤={-r0['mdd']:+.1f}%", flush=True)
    print("[撮合拒绝] " + json.dumps(r0["rejects"], ensure_ascii=False))
    out = ROOT / "artifacts" / f"institutional_results_{a.feature_set}_purged{pdays}.json"
    out.write_text(json.dumps({"features": features, "feature_set": a.feature_set,
                               "purge_days": pdays, "reports": reports,
                               "benchmarks": benchmarks, "ic": ic,
                               "diagnostics": r0["rejects"]},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")

    if a.save_model:
        import joblib
        train = sorted(rows)
        X = np.asarray([[r[f] for f in features] for k in train for r in rows[k]], dtype=float)
        y = np.asarray([_label(r, a.label) for k in train for r in rows[k]], dtype=float)
        usable = [j for j in range(X.shape[1]) if np.isfinite(X[:, j]).any()]
        cols = [features[j] for j in usable]
        model = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                              Ridge(alpha=100.0)).fit(X[:, usable], y)
        mp = Path(a.save_model); mp.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump({"model": model, "features": cols, "feature_set": a.feature_set,
                     "trained_through": days[train[-1]], "n_samples": len(y),
                     "universe": "PIT mainboard + ST/delist + la_check"}, mp)
        print(f"模型 → {mp}（{len(y)} 样本 / {len(cols)} 特征）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
