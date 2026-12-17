"""精简后保留的小型离线回归。任何测试均不得调用飞书或正式运行入口。"""

import ast
import csv
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

import pytest

from scripts import (
    check_project_isolation,
    feishu_track_sheet,
    gen_scripts_index,
    screen_v7,
)
from tests.release import tables

ROOT = Path(__file__).resolve().parents[1]


def test_active_release_and_read_only_reports():
    assert check_project_isolation.audit() == []
    assert (
        gen_scripts_index.INDEX.read_text(encoding="utf8") == gen_scripts_index.render()
    )
    tables.verify()
    with (ROOT / "tests/release/ledger.csv").open(encoding="utf8", newline="") as f:
        rows = list(csv.DictReader(f))
    main = [r for r in rows if r["start"] == "20200101" and r["mode"] == "matched"]
    assert len(main) == 1
    # 口径是实际空仓时发出的预留单。全部候选上的触发次数不能替代这项计数。
    row = main[0]
    assert [int(row[k]) for k in ("orders", "veto", "small", "buy", "n", "w")] == [
        116,
        5,
        13,
        107,
        107,
        74,
    ]


def test_current_documentation_references_exist():
    files = [
        ROOT / n
        for n in (
            "AGENTS.md",
            "README.md",
            "overview.md",
            "scripts/README.md",
            "tests/release/README.md",
            "dsh-plugin-v2/README.md",
            "dsh-plugin-v2/lib/lab/README.md",
        )
    ]
    for path in [*files, *(ROOT / "docs").glob("*.md")]:
        for link in re.findall(r"\]\(([^)\n]+)\)", path.read_text(encoding="utf8")):
            target = urlsplit(link)
            if not target.scheme and target.path:
                assert (path.parent / unquote(target.path)).exists(), (path, link)


@pytest.mark.parametrize(
    ("status", "response"),
    [
        (403, {"code": 0, "tenant_access_token": "unused"}),
        (200, {"code": 1, "tenant_access_token": "unused"}),
        (200, {"code": 0}),
        (200, {"code": 0, "tenant_access_token": ""}),
    ],
)
def test_auth_fails_closed_on_http_and_tenant_errors(status, response, monkeypatch):
    fake = feishu_track_sheet
    monkeypatch.setattr(fake, "_app_creds", lambda: ("fake", "unused"))
    monkeypatch.setattr(fake, "_api", lambda *a: (status, response))
    with pytest.raises(ValueError, match="飞书租户认证失败"):
        fake.tenant_token()


def test_auth_reads_local_profile_and_uses_tenant_token(monkeypatch, tmp_path):
    fake = feishu_track_sheet
    cfg = tmp_path / "example.yml"
    monkeypatch.setattr(fake, "DSH_CFG", cfg)
    cfg.write_text("cli_demo:\n  name: test\n  appSecret: example\n", encoding="utf8")

    def exchange(url, payload):
        assert url.startswith("https://open.feishu.cn/")
        assert payload == {"app_id": "cli_demo", "app_secret": "example"}
        return 200, {"code": 0, "tenant_access_token": "sample"}

    monkeypatch.setattr(fake, "_api", exchange)
    assert fake.tenant_token() == "sample"
    cfg.write_text("", encoding="utf8")
    with pytest.raises(ValueError, match="缺少飞书应用凭据"):
        fake.tenant_token()


def test_local_screen_uses_only_the_lab_and_a_temporary_result(monkeypatch, tmp_path):
    source, output = tmp_path / "input.json", tmp_path / "out.json"
    source.write_text('{"strict": true, "as_of": "20261216"}', encoding="utf8")
    monkeypatch.setattr(
        sys, "argv", ["screen_v7.py", "--input", str(source), "--output", str(output)]
    )
    results = []

    def record(cmd, **kwargs):
        script = Path(cmd[1])
        assert script == ROOT / "dsh-plugin-v2/lib/lab/pick_lab.py"
        tree = ast.parse(script.read_text(encoding="utf-8-sig"))
        flags = {
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        }
        assert set(cmd[2::2]) <= flags
        assert cmd[cmd.index("--end") + 1] == "20261216"
        result = Path(cmd[cmd.index("--out") + 1])
        assert "v7-screen-" in result.parent.name
        results.append(result)
        result.write_text('{"date":"20261216","candidates":[]}', encoding="utf8")

    monkeypatch.setattr(screen_v7.subprocess, "run", record)
    assert screen_v7.main() == 0
    assert len(results) == 1 and not results[0].exists()
    assert json.loads(output.read_text(encoding="utf8"))["count"] == 0
