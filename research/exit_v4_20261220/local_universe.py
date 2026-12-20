"""保留其余 351 个证券日的本机旁证。仅读本地已有缓存，不能增加研究段或放宽成交。"""

import json

from . import finalbook, local, local_extra

FILE = local.FILE.with_name("other_evidence.json")


def data():
    base, q, b = local.sample()
    quotes = finalbook.gather("orders")[b.columns].drop_duplicates()
    assert len(quotes) == 820 and not quotes.duplicated(["day", "symbol"]).any()
    covered = {(r.day, r.symbol) for r in b.itertuples()}
    covered.update(
        (day, sym) for day, sym, *_ in json.loads(local_extra.FILE.read_bytes())
    )
    extra = quotes[
        [(r.day, r.symbol) not in covered for r in quotes.itertuples()]
    ].sort_values(["day", "symbol"])
    assert len(extra) == 351
    auction, vals = local.quotescan(base, q.iloc[:0], extra)
    known = json.loads(local.FILE.read_bytes())["auction"]
    assert all(v in known for v in auction)
    return (
        json.dumps(vals, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode()


if __name__ == "__main__":
    assert __debug__ and FILE.read_bytes().replace(b"\r\n", b"\n") == data()
    print("全标签新增本机证据一致。")
