"""D02 低市值反弹。按信号日收盘后的日频总市值（万元）排名，要求次日开盘前可得。"""
import json
import numpy as np

from research.discovery.dataset import DATA, OUT, START, END, PANEL, digest, read, save

BASIC = DATA / f"alt/basic_{START}-{END}.pkl"
CAP = OUT / "cap.npy"
PATTERNS = ("micro", "breadth", "discount", "both")


def prepare():
    with np.load(PANEL, allow_pickle=False) as p:
        days, codes = p["days"].tolist(), p["codes"].tolist()
    mv = np.full((len(days), len(codes)), np.nan)
    daily = read(BASIC)
    for i, d in enumerate(days):
        rows = daily.pop(d)
        mv[i] = [rows.get(c, {}).get("total_mv") or np.nan for c in codes]
    np.save(CAP, mv)
    save(OUT / "cap_inputs.json", {path.name: digest(path) for path in (BASIC, CAP, PANEL)})


def signals(p, mv):
    px = p.close * p.factor
    valid = p.valid & np.isfinite(px) & (px > 0)
    for q in (p.open, p.high, p.low, p.close, p.amount):
        valid &= np.isfinite(q) & (q > 0)
    valid &= (p.low <= p.close) & (p.high >= p.close)
    out = {pat: np.full(len(p.days), -1, dtype=int) for pat in PATTERNS}
    for i in range(23, len(p.days)):
        js = np.flatnonzero(valid[i-23:i+1].all(axis=0))
        if not js.size:
            continue
        here = px[i, js]
        breadth = np.mean(here > px[i-19:i+1, js].mean(axis=0))
        ok = ((np.median(p.amount[i-19:i+1, js], axis=0) >= 20_000)
              & (p.amount[i, js] >= 15_000) & (p.high[i, js] > p.low[i, js])
              & (p.close[i, js] >= 3) & (np.abs(here / px[i-1, js] - 1) < .05 - 1e-12)
              & (np.abs(here / px[i-5, js] - 1) <= .10 + 1e-12)
              & np.isfinite(mv[i, js]) & (mv[i, js] > 0))
        js = js[ok]
        if not js.size:
            continue
        first = js[np.argmin(mv[i, js])]
        out["micro"][i] = first
        if breadth >= .40:
            out["breadth"][i] = first
        discount = ((px[i, js] < px[i-4:i+1, js].mean(axis=0))
                    & (p.amount[i, js] <= p.amount[i-20:i, js].mean(axis=0)))
        js = js[discount]
        if js.size:
            first = js[np.argmin(mv[i, js])]
            out["discount"][i] = first
            if breadth >= .40:
                out["both"][i] = first
    return out


def shortlist(p, end):
    if p.days[-1] > end:
        raise ValueError("数据超出研究阶段")
    meta = json.loads((OUT / "cap_inputs.json").read_text(encoding="utf8"))
    if any(meta[path.name] != digest(path) for path in (BASIC, CAP, PANEL)):
        raise ValueError("市值矩阵或数据已变化")
    return signals(p, np.load(CAP, allow_pickle=False)[:len(p.days)])


if __name__ == "__main__":
    prepare()
