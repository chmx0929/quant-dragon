"""Replay the preregistered, one-parameter market and sector filters against a v7 baseline."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "reports/v7_sector_comparison/fund_qfq_full/etf.json"
OUT = ROOT / "reports/v7_frontier/regime"
CANDIDATES = {
    "limit30": ("min_limit_up", 30), "limit35": ("min_limit_up", 35),
    "limit45": ("min_limit_up", 45), "limit50": ("min_limit_up", 50),
    "sector2": ("min_sec_ret5", 2.0), "sector25": ("min_sec_ret5", 2.5),
    "sector35": ("min_sec_ret5", 3.5), "sector4": ("min_sec_ret5", 4.0),
    "sent30": ("sent_min", 30.0), "sent40": ("sent_min", 40.0),
}


def run(slug, meta, out_dir):
    key, value = CANDIDATES[slug]
    expected = dict(meta["params"], **{key: value})
    target = out_dir / f"{slug}.json"
    tmp = target.with_suffix(f".{os.getpid()}.tmp")
    args = [sys.executable, "-X", "utf8", meta["kernel"], "--cache", meta["cache"],
            "--industry-etf-cache", meta["industry_etf_cache"], "--out", str(tmp)]
    # Every flag comes from the baseline trade record, including historical defaults.
    for name, val in expected.items():
        args.extend(["--" + name.replace("_", "-"), str(val)])
    try:
        subprocess.run(args, cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        product = json.loads(tmp.read_text(encoding="utf-8"))
        observed = product["meta"]
        if observed["params"] != expected or observed["industry_etf"]["sha256"] != meta["industry_etf"]["sha256"]:
            raise ValueError(f"{slug}: 参数或行业 ETF 输入与基准不一致")
        if (observed["cache"] != meta["cache"] or observed["start"] != meta["start"]
                or observed["end"] != meta["end"] or observed["price_bounds"]["missing"]):
            raise ValueError(f"{slug}: 股票行情、回放日期或官方价格边界不一致")
        try:
            os.link(tmp, target)
        except FileExistsError:
            old = json.loads(target.read_text(encoding="utf8"))
            if any(old[k] != product[k] for k in ("trades", "open_positions")) or old["meta"]["params"] != expected:
                raise ValueError(f"{slug}: 回放与冻结逐笔/参数不同，请选择独立输出目录")
        print(f"{slug}: {product['n']} closed, {len(product['open_positions'])} open", flush=True)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--out-dir", type=Path, default=OUT)
    parser.add_argument("--only", nargs="+", choices=tuple(CANDIDATES))
    args = parser.parse_args()
    meta = json.loads(args.base.read_text(encoding="utf-8"))["meta"]
    if (meta["start"], meta["end"], meta["params"]["min_limit_up"], meta["params"]["min_sec_ret5"],
        meta["params"]["sent_min"]) != ("20220104", "20261204", 40, 3, 35):
        parser.error("基准已变更，请用 --base 指定此次预注册的正式基准")
    out_dir = args.out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    for slug in args.only or CANDIDATES:
        run(slug, meta, out_dir)


if __name__ == "__main__":
    main()
