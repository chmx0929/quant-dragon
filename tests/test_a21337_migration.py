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
    assert c.REBOUND_ENTRY_CAP == 5.0 and c.VOLUME_ENTRY_CAP == 0.0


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
    counts = dict(base=3049, allowed=2847, s1m_removed=1, overnight=2846, c1=1086, c1s=713, c2=705,
                  s19_tech=17, s19_evidence=17, s19_strong=16, s19_candidates=0,
                  s20_tech=5, s20_evidence=5, s20_strong=3, s20_candidates=0,
                  final=0, market_gate=False, sentiment=30, limit_up=40,
                  advance=0.21, branch="放量启动",
                  codes=dict(s20_tech=["002371.SZ", "002931.SZ", "603061.SH", "603080.SH", "603179.SH"],
                             s20_evidence=["002371.SZ", "002931.SZ", "603061.SH", "603080.SH", "603179.SH"],
                             s20_strong=["002371.SZ", "002931.SZ", "603179.SH"],
                             c2_removed=["000607.SZ"]))
    plan = dict(date="20261215", pool_base=3049, pool_allowed=2847, pool_overnight=1,
                n_rebound=0, n_volume=0, has_buy=False, code="", sentiment=30,
                limit_up=40, market_gate=False, advance=0.21, branch="放量启动", funnel_counts=counts)
    rows = _funnel_rows(plan)
    assert FUNNEL_HEADER == ["基准日", "层级", "规则", "剩余股票数", "剔除股票数",
                             "剩余候选（≤9只列代码）", "剔除候选（≤9只列代码）", "档案"]
    levels = [r[1] for r in rows]
    assert levels == (["分支判断"] * 2 + ["选股池"] * 3 + ["概念层"] * 3 + [""]
                      + ["个股层·超跌修复"] * 5 + [""] + ["个股层·放量启动"] * 5
                      + ["最终候选"] + ["大盘层"] * 3)
    assert rows[1][2].endswith("→ 放量启动")
    assert rows[3][3] == "2847" and rows[3][4] == "202"
    assert rows[4][3] == "2846" and rows[4][4] == "1"
    assert rows[5][3] == "1086" and rows[5][4] == "1760"
    assert rows[6][3] == "713" and rows[6][4] == "373"
    assert rows[7][3] == "705" and rows[7][4] == "8"
    assert rows[7][6] == "000607.SZ"
    assert rows[10][2].startswith("S19 超跌修复-技术")
    assert rows[16][2].startswith("S20 放量启动-技术")
    assert rows[16][3] == "5" and rows[16][4] == "700"
    assert rows[16][5] == "002371.SZ、002931.SZ、603061.SH、603080.SH、603179.SH"
    assert rows[16][1] == "个股层·放量启动"
    assert rows[20][2].startswith("最终候选（当前：放量启动）")
    assert rows[-1][3] == "0" and rows[-1][4] == "0"
    s19 = [r for r in rows if r[1] == "个股层·超跌修复" and not r[2].startswith("【")]
    s20 = [r for r in rows if r[1] == "个股层·放量启动" and not r[2].startswith("【")]
    assert [r[3] for r in s19] == ["17", "17", "16", "0"]
    assert [r[3] for r in s20] == ["5", "5", "3", "0"]
