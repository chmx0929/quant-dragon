"""只读复建 12 月 17 日验证面板。仅解码既有研究原料，不导入已退役程序。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json
import hashlib
import numpy as np
import pandas as pd

from tests.release import simulation
from online.a21337 import model
from config import a21337 as cfg

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DATA = ROOT / "artifacts/a21337_validation_20261217"
CONF = DATA / "confirmed"
OUT = HERE / "results"
CACHE = ROOT / "tmp/regime_run_20261219"
TAPE = DATA / "tape"
IDENT = CONF / "identity"
MPOS = ["above20", "advance", "market_vol"]
NAMES = "days codes valid eligible allowed sale ref open high low ceil floor factor mark opening features".split()
SEALED = "c796d2c4e3cef1dc1b9940d63365cc369b49ec3382a410fd849af8032bf7ce0b"


def digest(path):
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def get(path):
    return json.loads(path.read_bytes())


def verify(path, checksum):
    if digest(path) != checksum:
        raise ValueError(f"研究输入与原校验记录不符 {path}")
    return path


@dataclass
class Panel:
    early: bool
    days: np.ndarray
    codes: np.ndarray
    f: np.ndarray
    eligible: np.ndarray
    valid: np.ndarray
    market: pd.DataFrame
    arrays: dict

    def bars(self, t, j):
        # 对齐发布包的 15 个行情字段，只用于指定交易日的结算。
        a = self.arrays

        def col(name):
            return a[name][t, j]

        close = np.where(
            (col("open") > 0) & np.isfinite(self.f[t, j, 8]),
            np.rint(self.f[t, j, 8].astype(float) * 100),
            0,
        )
        return np.stack(
            [
                col("ref"),
                col("open"),
                col("high"),
                col("low"),
                close,
                col("ceil"),
                col("floor"),
                col("factor"),
                col("mark"),
                col("allowed"),
                col("sale"),
                col("executable"),
                col("auction"),
                col("opening"),
                ~self.valid[t, j] & ~col("allowed"),
            ],
            axis=-1,
        ).astype(float)


def apply_cases(a, early):
    """只采用同一日能见到的公告和解除记录，分别作用于收盘和次晨。"""
    days = a["days"]
    idx = {c: j for j, c in enumerate(a["codes"])}
    file = CONF / "old_cases/timeline.csv"
    verify(file, get(file.with_name("report.json"))["timeline"])
    for r in pd.read_csv(file, dtype=str, keep_default_na=False).itertuples():
        if r.code not in idx:
            continue
        j = idx[r.code]
        end = len(days) if not r.resolved else days.searchsorted(r.resolved)
        for name, start in [("eligible", r.close), ("allowed", r.morning)]:
            assert start >= r.day
            a[name][days.searchsorted(start) : end, j] = False
    if early:
        file = CONF / "supplement/unlocks.csv"
        verify(file, get(file.with_suffix(".json"))["sha"])
        for r in pd.read_csv(file, dtype=str, keep_default_na=False).itertuples():
            if r.date <= "20161231" and r.code in idx:
                interval = slice(
                    days.searchsorted(r.known), days.searchsorted(r.stop, side="right")
                )
                for name in ("eligible", "allowed"):
                    a[name][interval, idx[r.code]] = False


def restore_main():
    info = get(TAPE / "index.json")
    for name in NAMES:
        verify(TAPE / (name + ".npy"), info["files"][name + ".npy"])
    # mmap_mode=c 是内存写时复制。下列精度、更名及日期修正均不会写回原始数组。
    a = {
        name: np.load(TAPE / (name + ".npy"), mmap_mode="c", allow_pickle=False)
        for name in NAMES
    }
    dates = a["days"]
    path = TAPE / "continuity.npz"
    with np.load(verify(path, get(path.with_suffix(".json"))["checksum"])) as extra:
        a["eligible"] &= ~extra["close"]
        a["allowed"] &= ~extra["morning"]
    path = TAPE / "preopen.npz"
    with np.load(verify(path, get(path.with_suffix(".json"))["rejected"])) as rej:
        good = ~rej["rejected"]
    archive = DATA / "preopen_2017"
    hashes = get(archive / "index.json")["hashes"]
    for i, day in enumerate(dates[: dates.searchsorted("20180101")]):
        path = verify(archive / (day + ".npz"), hashes[day])
        with np.load(path) as z:
            assert z["day"].item() == day
            ref = z["ref"][:, -3:]
        raw = np.column_stack([a[k][i] for k in ["ref", "floor", "ceil"]])
        good[i] &= (raw == ref).all(axis=1) & (ref > 0).all(axis=1)
    bounded = (a["floor"] > 0) & (a["ceil"] < 9999900) & (a["ceil"] > a["floor"])
    for k in ("valid", "eligible"):
        a[k] &= bounded
    for k in ("sale", "allowed"):
        a[k] &= bounded & good
    a["executable"] = a["valid"] & good

    def correct(changes):
        i, j, k = changes[:, :3].astype(int).T
        np.testing.assert_array_equal(a["features"][i, j, k], changes[:, 3])
        a["features"][i, j, k] = changes[:, 4]

    m = []
    for tag, src in [("past", "reconstruction_past"), ("recent", "market_recent")]:
        meta = get(CONF / (src + ".json"))
        with np.load(
            verify(CONF / f"precision_{tag}.npz", meta["precision"]["sha"])
        ) as z:
            correct(z["diff"])
        m.append(
            pd.read_csv(
                verify(CONF / f"market_{tag}.csv", meta["market_sha"]),
                dtype={"day": str},
                float_precision="round_trip",
            )[["day", *MPOS]]
        )
    m = pd.concat(m, ignore_index=True)
    path = IDENT / "adjustments.npz"
    meta = get(path.with_suffix(".json"))
    nationwide = pd.read_csv(
        verify(IDENT / "market.csv", meta["national"]), dtype={"day": str}
    )
    assert np.array_equal(m.day, dates) and np.array_equal(nationwide.day, dates)
    m = m.merge(
        nationwide[["day", "score", "count", "broken", "board", "up", "down"]],
        on="day",
        validate="1:1",
    )
    with np.load(verify(path, meta["sha"])) as z:
        correct(z["changes"])
        m.loc[z["interval"], MPOS] = z["market"]
        for name in [
            key.removesuffix("_index") for key in z.files if key.endswith("_index")
        ]:
            j = int(z[name + "_index"])
            assert a["codes"][j] == name
            for key in (
                "valid",
                "eligible",
                "allowed",
                "sale",
                "executable",
                "ref",
                "ceil",
                "floor",
            ):
                a[key][z[name + "_time"], j] = z[name + "_" + key]
    return a, m


def restore_early():
    folder = IDENT / "earlier"
    ext = CONF / "extended_before_2010"
    info = get(folder / "manifest.json")
    extra = get(ext / "manifest.json")
    verify(folder / "manifest.json", extra["original"])
    m = pd.read_csv(
        verify(folder / "market.csv", info["market"]),
        dtype={"day": str},
        float_precision="round_trip",
    )
    with (
        np.load(verify(folder / "fields.npz", info["fields"])) as z,
        np.load(verify(ext / "panel.npz", extra["cache"])) as z2,
    ):
        a = {
            name: (z2[name] if name in z2 else z[name])
            for name in [*NAMES, "executable"]
        }
        assert np.array_equal(a["days"], z["days"]) and np.array_equal(
            a["codes"], z["codes"]
        )
        m[["market_vol", "above20", "advance"]] = z2["market"]
    return a, m


def restore(early=False):
    if not __debug__:
        raise RuntimeError("请启用断言")
    assert (
        hashlib.sha256(
            (HERE / "PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == SEALED
    )
    assert cfg.FINGERPRINT == "bf664a9aff884408"
    a, m = restore_early() if early else restore_main()
    apply_cases(a, early)
    folder = CONF / "verified/print_source"
    if early:
        folder = folder / "earlier"
    a["auction"] = np.load(
        verify(folder / "passed.npy", get(folder / "coverage.json")["sha"]),
        allow_pickle=False,
    )
    assert a["auction"].shape == a["eligible"].shape
    days, codes = a.pop("days"), a.pop("codes")
    assert np.array_equal(days, m.day) and np.all(codes[1:] > codes[:-1])
    assert (days[1:] > days[:-1]).all()
    return Panel(
        early,
        days.astype(np.int32),
        codes,
        a.pop("features"),
        a.pop("eligible"),
        a.pop("valid"),
        m,
        a,
    )


def reproduce(p):
    frozen = simulation.read(p.early)
    start = p.days.searchsorted(frozen["days"][0])
    np.testing.assert_array_equal(p.days[start:], frozen["days"])
    actual = []
    stockdiff = []
    for t in range(start, len(p.days)):
        i = t - start
        day = p.days[t]
        s = p.market.iloc[t]
        leg, gate = model.branch(
            dict(
                above20=s.above20,
                advance=s.advance,
                market_vol=s.market_vol,
                sentiment=int(s.score),
                limit_up=int(s["count"]),
            )
        )
        j = model.rank(p.f[t], p.eligible[t], leg)[0] if gate else -1
        symbol = p.codes[j] if j >= 0 else ""
        if (
            symbol != frozen["symbols"][i]
            or (leg.buy if symbol else 0) != frozen["legs"][i]
        ):
            stockdiff.append((int(day), symbol, frozen["symbols"][i]))
        if frozen["legs"][i]:
            k = np.searchsorted(p.codes, frozen["symbols"][i])
            np.testing.assert_array_equal(p.f[t, k, :36], frozen["features"][i])
            n = min(54, len(p.days) - t + 5)
            ticks = p.bars(np.arange(t - 5, t - 5 + n), k)
            np.testing.assert_array_equal(ticks, frozen["quotes"][i, :n])
            actual.append(n)
    print(
        "核对",
        p.days[start],
        p.days[-1],
        len(p.days) - start,
        "原首名",
        len(actual),
        "行情行",
        sum(actual),
        "首名差异",
        len(stockdiff),
        stockdiff[:12],
        flush=True,
    )
    return stockdiff


if __name__ == "__main__":
    for early in [False, True]:
        reproduce(restore(early))
