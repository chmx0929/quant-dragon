"""明确否认只从当时已可用的归属中剔除。"""

from unittest.mock import patch
import argparse
import json
import numpy as np

from .. import peers
from ..settings import require
from . import confirm_menu as cm, denial, universal_links as ul
from .common import init, table, dump, digest

DIR = denial.DIR / "menus"


def evidence(z, confidence):
    path = denial.DIR / "status.parquet"
    info = path.with_suffix(".json")
    inputs = {
        str(f.name): digest(f)
        for f in [
            denial.DIR / "index.json",
            ul.root() / "summary.json",
            ul.root() / "confidence.json",
        ]
    }
    if info.exists():
        import pandas as pd

        meta = json.loads(info.read_bytes())
        require(
            meta["source"] == inputs and digest(path) == meta["hash"],
            "补充证据发生变化",
        )
        h = pd.read_parquet(path)
    else:
        p, _ = peers.load_panel()
        h = denial.values(p, z)
        table(path, h)
        dump(info, dict(source=inputs, hash=digest(path)))
    require(np.array_equal(h["原始730"], confidence.answer730), "原有答复时间不同")
    return h


def proposals(z, h, r, style):
    old = z.k.ge(0)
    yield "原序", old, None
    values = evidence(z, h)
    for kind in ("明确对象", "单项泛指"):
        for expiry in (730, 365, 1460):
            signal = values[kind + str(expiry)]
            ok = signal.ne(3)
            yield f"{kind}{expiry}", ok, None
            if expiry == 730:
                yield f"{kind}降序", old, ok
                yield f"{kind}优先确证", ok, z.ranked.eq(1) | signal.eq(2) | h.listed1
                yield f"{kind}不否决分项", ok | z.ranked.eq(1), None
    allowed = values["单项泛指1460"].ne(3)
    firm = z.ranked.eq(1) | values["明确对象730"].eq(2)
    ext = firm | h.listed5
    witness = z.sources.ge(1)
    capital = h.confirmed.ge(2)
    strict = (
        h.near.ge(3)
        & capital
        & z.partial.ge(0.3)
        & z.rho2.ge(0.45)
        & (r.age.to_numpy()[z.row] <= 30)
    )
    yield "仅有公司或特强", allowed & (firm | strict), None
    yield "自有或同伴或特强", allowed & (ext | witness | strict), None
    yield "公司或两位同行", allowed & (ext | h.support5.ge(2)), None
    yield (
        "强同群且有资金",
        allowed & (ext | (capital & z.rho2.ge(0.45) & z.partial.ge(0.20))),
        None,
    )
    yield "同时向上", allowed & (ext | witness | capital), None
    yield (
        "同群优先资金复查",
        allowed,
        np.where(strict, 3, np.where(witness | ext, 2, 1)),
    )


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--scopes", nargs="+", type=int, default=[2, 1, 3])
    cli.add_argument("--limit", type=int, default=0)
    opt = cli.parse_args()
    with (
        patch.object(cm, "folder", lambda style: DIR),
        patch.object(cm, "signals", proposals),
    ):
        for scope in opt.scopes:
            cm.run("all", str(scope), opt.limit, False)


if __name__ == "__main__":
    main()
