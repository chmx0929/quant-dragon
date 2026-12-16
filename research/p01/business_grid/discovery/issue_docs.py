"""核对首发、定增和重组公告的公开锁定期。所有发行人按同一规则检索。"""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from time import monotonic
import sys
import numpy as np
import pandas as pd
from . import event_docs as docs
from .common import init, digest, dump, table
from ..settings import OUT, require

DIR = docs.DIR / "issue_dates"
INC = r"上市公告书|上市报告书|股票发行结果|发行.*(?:股份|股票|股本).*?(?:变动|上市|登记完成)|股份登记完成|股票登记完成|新增股份上市|(?:完成|办理).{0,12}(?:股份|股票)登记|(?:锁定期|延长).{0,6}(?:锁定|限售|承诺)|(?:锁定|限售).{0,7}延长|追加承诺"
EX = r"可转债|可转换公司债|(?:公司|金融|企业|可交换|可续期)债|中期票据|短期融资|债券|优先股|发行结果.*?首次|法律意见|保荐|核查|独立财务顾问|提示性|律师|关于.*?回复|配股|限制性股票|激励|注销|期权|行权|交易异常|风险提示|上市公司收购|员工持股|质押|实施分红|解除限售|股权激励|减持|解禁|解锁|首次公开发行.*发行结果"


def catalogue():
    archive = DIR / "index.parquet"
    basis = docs.inventory()
    cols = ["ts_code", "ann_date", "title", "url", "rec_time"]
    if archive.is_file():
        saved = pd.read_parquet(archive)
        require(basis[cols].equals(saved[cols]), "公告题名库已改变")
    else:
        table(archive, basis)
    s = basis.title.fillna("")
    use = (
        s.str.contains(INC)
        & ~s.str.contains(EX)
        & basis.ann_date.between("20150101", "20261204")
    )
    use &= ~s.str.contains(
        "复牌|审核通过|审核结果|发审会|收到.*批复|获得.*批复|受理通知|预案|取消发行"
    )
    batch = basis[use].copy()
    x = batch.title
    batch["kind"] = np.select(
        [
            x.str.contains("延长|锁定期|追加承诺"),
            x.str.contains("首次公开发行|首次公开.*上市"),
            x.str.contains("并购|购买资产|换股|重组|支付现金"),
        ],
        ["延长", "首发", "重组"],
        default="其他发行",
    )
    batch["key"] = batch.url.fillna("").map(
        lambda v: sha256(v.replace("http://", "https://").encode()).hexdigest()[:20]
    )
    require(batch.groupby("key").url.nunique().eq(1).all(), "公告网址冲突")
    return batch.sort_values(
        ["ann_date", "ts_code", "key"], ascending=[False, True, True]
    )


def main():
    init()
    sys.path.append(str(OUT / "reader_more"))
    batch = catalogue()
    table(DIR / "titles.csv", batch)
    top = batch.drop_duplicates("key")
    print(batch.groupby("kind").size().to_dict(), len(top), flush=True)
    timer = monotonic()
    rows = []
    with ThreadPoolExecutor(3) as pool:
        for i, (row, record) in enumerate(
            zip(
                top.itertuples(), pool.map(docs.retrieve, top.itertuples()), strict=True
            ),
            1,
        ):
            record["path"] = str(row.url).split("/")[-1].upper()
            rows.append(docs.decode(record))
            if i % 50 == 0 or i == len(top):
                table(DIR / "progress.csv", pd.DataFrame(rows))
                print(
                    i,
                    len(top),
                    sum("error" in v for v in rows),
                    round(monotonic() - timer, 2),
                    flush=True,
                )
    results = batch.merge(pd.DataFrame(rows), on="key", validate="many_to_one")
    table(DIR / "documents.csv", results)
    dump(
        DIR / "audit.json",
        dict(
            total=len(results),
            unique=len(top),
            error=sum("error" in v for v in rows),
            files={
                s: digest(DIR / s)
                for s in ("titles.csv", "progress.csv", "documents.csv")
            },
        ),
    )


if __name__ == "__main__":
    main()
