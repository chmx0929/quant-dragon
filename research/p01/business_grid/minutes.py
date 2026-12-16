"""对独立股票宽表触及的全部证券提取开盘后执行价格，永不写入项目分钟缓存。"""

from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
from research.p01.roles.execution import BARS, extract
from .settings import OUT, require, check, START, END
from .peers import load_panel


def main():
    check()
    p, _ = load_panel()
    a, b = p.pos[START], p.pos[END] + 1
    days = p.days[a:b]
    raw = pd.read_parquet(OUT / "universe.parquet")
    codes = sorted(raw.code.unique())
    out = np.full((len(BARS), len(p.days), len(p.codes)), np.nan)
    with ThreadPoolExecutor(max_workers=2) as pool:

        def quotes(code):
            return extract(code, days)

        for i, (code, matrix) in enumerate(
            zip(codes, pool.map(quotes, codes), strict=True)
        ):
            require(matrix is not None, "宽表成分无分钟线 " + code)
            col = p.col[code]
            out[:, a:b, col] = matrix.T
            if i % 200 == 0:
                print(i, len(codes), flush=True)
    np.save(OUT / "minute.npy", out)
    print(BARS, np.isfinite(out).sum(axis=(1, 2)), flush=True)


if __name__ == "__main__":
    main()
