"""自主研究的时点数据。从未复权行情和当日复权因子生成独立矩阵。"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import pickle

import numpy as np

from config import v7
from engine import v7_universe

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "artifacts/discovery"
DATA = ROOT / "data"
START, END = "20220104", "20261211"
RAW = DATA / f"backtest/cache/marketx_raw_{START}_{END}.pkl"
ADJ = DATA / "adj/adj_factor.pkl"
MASTER = DATA / "alt/v7_security_master.pkl"
PANEL = OUT / "panel.npz"
FIELDS = ("open", "high", "low", "close", "pre_close", "amount")


def read(path):
    with path.open("rb") as f:
        return pickle.load(f)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf8")
    tmp.replace(path)


def check_period(end):
    if not v7.research_allowed(end, "tuning")[0] or not START <= end <= END:
        raise ValueError(f"超出研究区间 {end}")


@dataclass
class Panel:
    days: list
    codes: list
    valid: np.ndarray
    factor: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    pre_close: np.ndarray
    amount: np.ndarray

    def __post_init__(self):
        if not self.days or self.days != sorted(set(self.days)) or self.days[0] < START:
            raise ValueError("交易日必须递增且在研究窗口内")
        check_period(self.days[-1])
        shape = len(self.days), len(self.codes)
        if any(getattr(self, k).shape != shape for k in (*FIELDS, "valid", "factor")):
            raise ValueError("行情矩阵未按交易日与证券对齐")


def prepare():
    check_period(END)
    master = read(MASTER)
    if master["through"] < END:
        raise ValueError("证券主表覆盖不足")
    codes = sorted(c for c, (board, listed, delisted) in master["stocks"].items()
                   if board == "主板" and c.endswith((".SZ", ".SH")) and listed and listed <= END
                   and (not delisted or delisted > START) and not v7.is_excluded_code(c))
    col = {c: j for j, c in enumerate(codes)}
    raw = read(RAW)
    days = sorted(raw)
    if days[0] != START or days[-1] != END or len(days) != 1197:
        raise ValueError("原始日线窗口与预期不符")
    shape = len(days), len(codes)
    arrays = {k: np.full(shape, np.nan) for k in FIELDS}
    # 每天转换后释放当日行情，避免复权因子和整份原始日线同时常驻。
    for i, day in enumerate(days):
        for code, bar in raw.pop(day).items():
            if code not in col:
                continue
            j = col[code]
            for key, values in arrays.items():
                values[i, j] = bar.get(key) or np.nan
    del raw
    factors = read(ADJ)
    if not set(days) <= factors.keys():
        raise ValueError("缺少复权因子交易日")
    valid = np.zeros(shape, dtype=bool)
    factor = np.full(shape, np.nan)
    for i, day in enumerate(days):
        for code, j in col.items():
            # 当前及更早日期可使用上市、退市和简称生效区间，不能以今天的简称回填。
            if i >= 60 and master["stocks"][code][1] <= days[i - 60]:
                valid[i, j] = v7_universe.eligible(master, code, day)
            factor[i, j] = factors[day].get(code) or np.nan
    del factors
    OUT.mkdir(parents=True, exist_ok=True)
    tmp = PANEL.with_name("panel.tmp.npz")
    np.savez(tmp, days=days, codes=codes, factor=factor, valid=valid, **arrays)
    tmp.replace(PANEL)
    save(OUT / "inputs.json", {
        "sha256": {f.name: digest(f) for f in (RAW, ADJ, MASTER, PANEL)},
        "window": [days[0], days[-1]], "n_days": len(days), "n_codes": len(codes),
        "with_delist_date": sum(bool(master["stocks"][c][2] and master["stocks"][c][2] <= END)
                                for c in codes),
        "no_factor_with_close": int((np.isfinite(arrays["close"]) & ~np.isfinite(factor)).sum()),
    })
    print("已生成本机研究矩阵", shape, "成交额中位数（千元）", np.nanmedian(arrays["amount"]))


def load(end):
    check_period(end)
    meta = json.loads((OUT / "inputs.json").read_text(encoding="utf8"))
    if any(meta["sha256"].get(f.name) != digest(f) for f in (RAW, ADJ, MASTER, PANEL)):
        raise ValueError("原始数据或研究矩阵已变动，先重新执行 prepare")
    with np.load(PANEL, allow_pickle=False) as cache:
        days = [d for d in cache["days"].tolist() if d <= end]
        return Panel(days, cache["codes"].tolist(),
                     **{k: cache[k][:len(days)].copy() for k in (*FIELDS, "valid", "factor")})


if __name__ == "__main__":
    prepare()
