#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QuantBox 独立筛选器。用实验室本地副本生成临时报告，不依赖已归档的正式选股入口。

默认参数取自 config/v7.py。自定义表单（strict=true）按勾选的信号启用对应默认门槛，
显式填写的数值优先。输出包含实际传给选股器的表单条件。

用法：
  python scripts/screen_v7.py --input in.json --output out.json
入参（都可缺省）：
  pct_min, pct_max, vol_ratio_min, mkt_max_yi, amt_min_wan,
  require_ma28(bool), require_sector_bull(bool), require_concept(bool), sector_gate_pct,
  type(B), max_pick(int), rank(insec|sector|gain|conc), as_of(YYYYMMDD)
"""
from __future__ import annotations
import argparse, json, subprocess, sys
import os
from tempfile import TemporaryDirectory
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from config import v7 as V7  # noqa: E402


def conditions(p: dict) -> dict:
    """分别解析空白表单、已勾选的 V7 信号及用户填写的数值。"""
    strict = bool(p.get("strict", False))

    def pick(key, default_ui, default_cfg):
        if key in p and p[key] not in (None, ""):
            return p[key]
        return default_ui if strict else default_cfg

    return {
        "type": p.get("type") or V7.TYPES,
        "pct_min": pick("pct_min", V7.PCT_B if p.get("use_breakout_default") else 0.0, V7.PCT_B),
        "pct_max": pick("pct_max", V7.PCT_MAX, V7.PCT_MAX),
        "vol_ratio_min": pick("vol_ratio_min", V7.VOL_B if p.get("use_breakout_default") else 1.0, V7.VOL_B),
        "require_ma28": bool(pick("require_ma28", False, bool(V7.ENTRY_MA28))),
        "require_sector_bull": bool(pick("require_sector_bull", False, bool(V7.ALIGN_MODE))),
        "require_concept": bool(pick("require_concept", False, bool(V7.CONCEPT_MODE))),
        "sector_gate_pct": pick("sector_gate_pct", V7.MIN_SEC_RET5 if p.get("use_sector_default") else -99.0,
                                V7.MIN_SEC_RET5),
        "max_pick": max(1, int(pick("max_pick", 3, V7.MAX_POS))),
        "rank": str(pick("rank", "gain", V7.RANK)),
        "mkt_max_yi": float(pick("mkt_max_yi", 1e9, V7.MAX_MV_YI)),
        "amt_min_wan": float(pick("amt_min_wan", 0.0, V7.MIN_AMT / 1e4)),
    }


def build_args(p: dict) -> list[str]:
    conf = conditions(p)
    args = [
        "--types", conf["type"], "--pct-b", str(conf["pct_min"]), "--pct-max", str(conf["pct_max"]),
        "--vol-b", str(conf["vol_ratio_min"]), "--entry-ma28", str(int(conf["require_ma28"])),
        "--align-mode", str(int(conf["require_sector_bull"])), "--concept-mode", str(int(conf["require_concept"])),
        "--min-sec-ret5", str(conf["sector_gate_pct"]), "--max-mv", str(conf["mkt_max_yi"]),
        "--min-amt", str(conf["amt_min_wan"] * 1e4), "--max-pos", str(conf["max_pick"]), "--rank", conf["rank"],
        "--sector-rank", str(V7.SECTOR_RANK),
        "--top-sector", str(V7.TOP_SECTOR),
    ]
    if p.get("as_of"):
        args += ["--end", str(p["as_of"])]
    return args


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    a = ap.parse_args()
    p = json.loads(Path(a.input).read_text(encoding="utf-8-sig") or "{}")
    cmd = [sys.executable, str(ROOT / "dsh-plugin-v2" / "lib" / "lab" / "pick_lab.py")] + build_args(p)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    with TemporaryDirectory(prefix="v7-screen-") as temp:
        result = Path(temp) / "pick.json"
        try:
            subprocess.run([*cmd, "--out", str(result)], cwd=ROOT, check=True, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=600, env=env)
            data = json.loads(result.read_text(encoding="utf-8"))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            message = (getattr(exc, "stderr", "") or str(exc))[-600:]
            if isinstance(message, bytes):
                message = message.decode("utf-8", errors="replace")
            Path(a.output).write_text(json.dumps({"ok": False, "error": message}, ensure_ascii=False), encoding="utf-8")
            return 2
    cands = data.get("candidates") or []
    out = {
        "ok": True,
        "engine": "v7-local",
        "as_of": data.get("date"),
        "market": data.get("market"),
        "strict": bool(p.get("strict", False)),
        "conditions": conditions(p),
        "count": len(cands),
        "picks": [
            {
                "ts_code": c.get("code"), "name": c.get("name"),
                "pct": c.get("pct"), "amt_yi": c.get("amt_yi"), "signal_close": c.get("signal_close"),
                "sector": c.get("sector"), "sector_5d": c.get("sector_5d"),
                "sector_etf": c.get("sector_etf"), "sector_etf_code": c.get("sector_etf_code"),
                "concepts": c.get("concepts"), "type": c.get("type"),
                "gain_since_low": c.get("gain_since_low"),
            }
            for c in cands
        ],
        "command": " ".join(cmd[1:]),
    }
    Path(a.output).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"count": out["count"], "as_of": out["as_of"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
