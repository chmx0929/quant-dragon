"""补查分批规则新增的证券日，只读本机并与封存的七条逐项比较。"""

import json

from . import combined, local

FILE = local.FILE.with_name("extra_evidence.json")


def data():
    base, q, initial = local.sample()
    book = combined.gather(
        "orders", [k for k in combined.overview().index if k.startswith("J_")]
    )
    weeks = book[initial.columns].drop_duplicates()
    extra = weeks.merge(
        initial[["day", "symbol"]], on=["day", "symbol"], how="left", indicator=True
    )
    extra = extra[extra._merge.eq("left_only")].sort_values(["day", "symbol"])
    assert len(extra) == 7 and not extra.duplicated(["day", "symbol"]).any()
    auction, vals = local.quotescan(base, q.iloc[:0], extra)
    known = json.loads(local.FILE.read_bytes())["auction"]
    assert all(v in known for v in auction)
    return (
        json.dumps(vals, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        + "\n"
    ).encode()


if __name__ == "__main__":
    assert __debug__ and FILE.read_bytes().replace(b"\r\n", b"\n") == data()
    print("分批委托核对一致。")
