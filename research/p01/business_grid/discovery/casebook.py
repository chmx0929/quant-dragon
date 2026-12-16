"""只读人工语义抽查和可追查原件，不向任何信号程序提供数据。"""

from pathlib import Path
from hashlib import sha256
import gzip
import json
import numpy as np
import pandas as pd
from . import gross, filing_verify as fv, answers
from .common import table, dump, init, digest
from ..settings import require

NOTES = Path(__file__).with_name("reviewed_overrides.csv")
KEY = ["code", "signal", "concept"]
DIRECT = ("主营分项", "概念内规模")


def independent(out, extra=None):
    q = out / "citations.csv"
    require(
        digest(q) == json.loads((out / "sources.json").read_bytes())["sha"],
        "财报核对结果有变",
    )
    x = pd.read_csv(
        q,
        dtype={"signal": str, "actual_date": str, "period": str},
        keep_default_na=False,
    )
    labels = pd.read_csv(
        NOTES, dtype={"signal": str, "reply": str}, keep_default_na=False
    )
    if extra is not None:
        labels = pd.concat(
            [
                labels,
                *[
                    pd.read_csv(
                        p, dtype={"signal": str, "reply": str}, keep_default_na=False
                    )
                    for p in extra
                ],
            ],
            ignore_index=True,
        )
        labels = labels.merge(
            x.loc[x.override, KEY], on=KEY, how="inner", validate="one_to_one"
        )
    x = x.merge(labels, on=KEY, how="left", validate="one_to_one")
    rows = x.override
    require(x.actual_date.lt(x.signal).all(), "未来报告无法作证")
    require(
        np.array_equal(rows, x.pdf_page.notna()) and len(labels) == rows.sum(),
        "例外语义核查未覆盖或范围变化",
    )
    require(x.loc[~rows, "amount_confirmed"].eq(True).all(), "主业或规模分项缺少原件")
    x["answer_id"] = ""
    x["answer_time"] = ""
    for row in x[rows].itertuples():
        path = fv.CACHE / (row.hash + ".pages.gz")
        pages = json.loads(gzip.decompress(path.read_bytes()))
        require(
            row.pin in pages[int(row.pdf_page) - 1], "原件页码或文字错误 " + row.code
        )
        if not row.reply:
            continue
        resp = answers.get(row.code)
        eligible = resp[
            (resp.visible == row.reply) & resp.a.str.contains(row.answer, regex=False)
        ]
        require(
            row.reply < row.signal and len(eligible) > 0,
            "答复晚于当时或不可复核 " + row.code,
        )
        a = eligible.iloc[-1]
        x.at[row.Index, "answer_time"] = a.pub_time
        x.at[row.Index, "answer_id"] = sha256(a.a.encode("utf8")).hexdigest()
    x.loc[~rows, "relation"] = x.loc[~rows, "grade"]
    x.loc[~rows, "pdf_page"] = x.loc[~rows, "amount_page"]
    x["pdf_page"] = x.pdf_page.astype(int)
    x["manual_url"] = x.url + "#page=" + x.pdf_page.astype(str)
    x.loc[~rows, "manual_url"] = x.loc[~rows, "link"]
    require(
        x.pdf_page.gt(0).all() and x.manual_url.str.startswith("https://").all(),
        "缺少实际页码",
    )
    return x


def main():
    init()
    folder = gross.DIR / "issuer_review"
    x = independent(folder)
    src = pd.read_parquet(gross.DIR / "seam/orders.parquet")
    q = src[src.entry.ne("")]
    outputs = q.merge(x, on=["signal", "code", "k"], validate="many_to_one")
    require(len(outputs) == len(q), "成交无原始依据")
    table(folder / "evidence.csv", x)
    table(folder / "orders.parquet", outputs)
    g = outputs.groupby(
        ["strategy", "seed", "delay", "gate", "begin", "relation"],
        as_index=False,
        dropna=False,
    ).size()
    table(folder / "groups.csv", g)
    summary = x.relation.value_counts().to_dict()
    dump(
        folder / "verification.json",
        dict(
            rows=len(x),
            groups=summary,
            answers=int(x.answer_time.ne("").sum()),
            notes=digest(NOTES),
            evidence=digest(folder / "evidence.csv"),
        ),
    )
    print(summary, flush=True)


if __name__ == "__main__":
    main()
