import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_a21337_config():
    import config.a21337 as c
    assert c.RULE_PROFILE == "a21337_v1"
    assert c.STATUS == "production_pending"
    assert c.CONCEPTS == 323
    assert c.SENTIMENT_MIN == 50 and c.LIMIT_UP_MIN == 80
    assert c.REBOUND_LOOKBACKS == (8, 9, 10, 11)
    assert c.REBOUND_DROP_PCT == 6.25
    assert c.VOLUME_AMOUNT_RATIO == 1.75


def test_a21337_feishu_config():
    cfg = json.loads((ROOT / "config/feishu_projects.json").read_text(encoding="utf-8"))
    assert cfg["a21337"]["spreadsheet_token"] == "EnCLsqYW9hzwGjtXLzAc2Hfjn5e"
    assert "a21337" in cfg


def test_a21337_bridge_guards():
    out = subprocess.run(
        [sys.executable, "scripts/a21337.py", "run", "--date", "20261217", "--no-feishu"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert out.returncode == 1
    assert "桥接版仅支持" in out.stdout
    out2 = subprocess.run(
        [sys.executable, "scripts/a21337.py", "push", "--date", "20261216", "--no-feishu"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert "A21337" in out2.stdout


def test_a21337_funnel_order_and_counts():
    from scripts.a21337 import FUNNEL_HEADER, _funnel_rows
    plan = dict(date="20261215", pool_base=3049, pool_allowed=2847, pool_overnight=1,
                n_rebound=0, n_volume=0, has_buy=False, code="", sentiment=30,
                limit_up=40, market_gate=False)
    rows = _funnel_rows(plan)
    assert FUNNEL_HEADER == ["基准日", "层级", "规则", "剩余", "剔除（≤9 只列代码）", "档案"]
    layers = [r[1] for r in rows]
    assert layers == ["选股池"] * 3 + ["概念层"] * 2 + ["个股层"] * 3 + ["大盘层"] * 3
    assert rows[1][3] == 2847 and rows[2][3] == 2846
    assert rows[-1][4] == "未通过"
