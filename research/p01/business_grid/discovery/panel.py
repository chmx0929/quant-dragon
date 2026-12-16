"""三层特征必须按同一只股票、同一交易日、同一个概念对齐。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
from ..settings import START, END, require
from ..peers import load_panel
from . import pool, warmup
from .links import DIR, blocks
from .common import digest

MODES = ("priority", "dynamic", "agree", "clear", "backed", "group", "plain", "stock")
MARKET = [
    "score",
    "count",
    "bull",
    "advance",
    "above20",
    "down_stop",
    "up_stop",
    "over5",
    "under5",
    "m1",
    "m5",
    "m20",
    "e1",
    "e5",
    "e20",
    "e_ma5",
    "e_ma20",
    "m_ma5",
    "m_ma20",
    "market_vol",
    "dispersion",
    "advance_5",
    "break20",
]
TECH = "price amount mv r1 r2 r3 r5 r10 r20 r60 ma5 ma7 ma10 ma20 ma60 before5 before7 before10 before20 slope20 gap body swing upper lower location turn pct_rank ret_y vol_y high5 high10 high20 high60 low5 low20 low60 width5 width20 vol5 vol10 vol20 vol60 std5 std20 std60 up5 top5 top20 bottom5 rsi5 rsi14 ema5 ema20 atr14 hit touched hit_y recent_hit recent_touch below5 flow20 pressure efficiency acc_volume touch5 touch10 touch20".split()
GROUP = "role age ng group_ret group_up weak strong".split()
EXTRA = "theme_n corr_best corr_second companions participation verified major front ratio clear".split()
CONCEPT = "r1 r3 r5 r10 r20 r60 ma5 ma7 ma10 ma20 ma60 high20 std20 bull normal prior5".split()


def assets(with_risk=True):
    p, waves = load_panel()
    warmup.apply(p)
    m = pd.read_csv(DIR / "market.csv", dtype={"day": str})
    c = np.load(DIR / "themes.npz", allow_pickle=False)
    price = {k: c[k] for k in c.files}
    c.close()
    proof = pd.read_parquet(DIR / "filings.parquet")
    ratios = np.full(proof.id.max() + 1, np.nan, dtype=np.float32)
    ratios[proof.id] = proof.ratio
    begin = p.pos[START]
    end = p.pos[END] + 1
    require(m.day.tolist() == p.days[begin:end], "市场日期未对齐")
    risk = pool.load(p) if with_risk else None
    return SimpleNamespace(
        p=p,
        waves=waves,
        risk=risk,
        market=m,
        concept=price,
        ratios=ratios,
        begin=begin,
        stop=end,
    )


def block(a, t, columns=TECH, check=False):
    name = DIR / f"links_{t}.parquet"
    price = DIR / f"stock_{t}.parquet"
    if check:
        for tag, path in [("links", name), ("stock", price)]:
            info = pd.read_csv(DIR / (tag + ".csv")).set_index("t").loc[t]
            require(info.sha256 == digest(path), "特征文件发生变化 " + str(path))
    q = pd.read_parquet(name, use_threads=False)
    z = pd.read_parquet(price, columns=columns, use_threads=False)
    require(len(q) == len(z), "股票行数不一致")
    return pd.concat([q, z], axis=1, copy=False)


def basic(q, mode):
    if mode in ("priority", "agree", "clear", "backed"):
        good = q.k >= 0
        if mode == "clear":
            good &= q.clear == 1
        if mode == "agree":
            good &= q.agree == 1
        if mode == "backed":
            good &= (q.proof >= 0) & (q.proof % 4 >= 2)
        return good
    if mode == "dynamic":
        return q.dyn >= 0
    if mode == "group":
        return q.group_k >= 0
    if mode == "plain":
        return q.plain >= 0
    if mode == "stock":
        return pd.Series(True, index=q.index)
    raise ValueError(mode)


def aligned(a, q, mode, scope="all"):
    # 所有拟单均在已知风险剔除后排序。诊断可单独读取未应用风险的特征。
    mask = basic(q, mode)
    if scope is not None:
        mask &= ~getattr(a.risk, scope)[q.t.to_numpy(), q.j.to_numpy()]
    z = q.loc[mask]
    part = z[["t", "j", *GROUP]].copy()
    if mode in ("priority", "agree", "clear", "backed"):
        k = z.k
        part["theme_n"] = z.same
        part["corr_best"] = z.rho1
        part["corr_second"] = z.rho2
        part["companions"] = z.same_ret
        part["participation"] = z.same_up
        part["clear"] = z.clear
        part["major"] = (z.proof % 4 == 3).astype("int8")
        part["front"] = (z.proof % 4 == 2).astype("int8")
        part["verified"] = part.major + part.front
        part["ratio"] = a.ratios[z.proof.to_numpy() // 4]
    else:
        # 纯价格映射不读取任何静态成分、财报、当前简介或由它们衍生的特征。
        part[["clear", "major", "front", "verified"]] = np.int8(0)
        part["ratio"] = np.float32(np.nan)
        if mode == "dynamic":
            k = z.dyn
            part["theme_n"] = z.dyn_n
            part["corr_best"] = z.rho60
            part["corr_second"] = z.rho20
            part["companions"] = z.dyn_ret
            part["participation"] = z.dyn_up
            part["clear"] = (
                (z.rho60 >= 0.50) & (z.rho20 >= 0.35) & (z.dyn_n >= 4)
            ).astype("int8")
        elif mode == "group":
            k = z.group_k
            part["theme_n"] = z.group_same
            part["corr_best"] = z.group_corr
            part["corr_second"] = np.float32(-2.0)
            part["companions"] = z.group_peer
            part["participation"] = z.group_up
        else:
            k = z.plain if mode == "plain" else pd.Series(np.int16(-1), index=z.index)
            part["theme_n"] = z.ng
            part["corr_best"] = np.float32(0.0)
            part["corr_second"] = np.float32(0.0)
            part["companions"] = z.group_ret
            part["participation"] = z.group_up
    part["theme"] = k
    t = part.t.to_numpy()
    if mode != "stock":
        for name in CONCEPT:
            part["c_" + name] = a.concept[name][t, k.to_numpy()]
    else:
        for name in CONCEPT:
            part["c_" + name] = np.float32(0.0)
    section = z[[c for c in q.columns if c in TECH]]
    part = pd.concat([part, section], axis=1, copy=False)
    return part


def slices(a, mode, scope="all", columns=TECH):
    for t, _ in blocks(a.p):
        yield aligned(a, block(a, t, columns), mode, scope)
