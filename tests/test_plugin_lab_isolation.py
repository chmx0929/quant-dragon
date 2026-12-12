"""QuantBox Lab 的离线检查，禁止启动行情或回测任务。"""
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "dsh-plugin-v2"
LAB = PLUGIN / "lib" / "lab"


@pytest.mark.parametrize(("script", "report"), [
    ("pick_lab.py", "reports/_lab_pick.json"),
    ("backtest_lab.py", "reports/_lab_bt.json"),
])
def test_lab_cli_defaults_and_help(script, report):
    # --help 在读行情前退出，帮助中的路径从实际 OUT 常量计算。
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", str(LAB / script), "--help"],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(ROOT)}, capture_output=True,
        encoding="utf-8", check=True, timeout=30,
    )
    assert report in result.stdout
    if script == "pick_lab.py":
        assert "--entry-ma " in result.stdout


@pytest.mark.skipif(not shutil.which("node"), reason="需要 Node.js 运行宿主路由")
def test_host_routes_fix_output_and_forward_ma(tmp_path):
    # 拦截 spawn 并发回空 JSON。用真实路由处理请求，验证请求体不能指定生产路径。
    program = r"""
import cp from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { EventEmitter } from "node:events";
const calls = [];
cp.spawn = (_, argv) => {
    calls.push(argv);
    const child = Object.assign(new EventEmitter(), { stdout: new EventEmitter(), stderr: new EventEmitter() });
    process.nextTick(() => { child.stdout.emit("data", "{}"); child.emit("close", 0); });
    return child;
};
syncBuiltinESMExports();
const { makeRoutes } = await import("./dsh-plugin-v2/lib/quant-backend.js");
const route = makeRoutes(process.env.QUANT_DRAGON_ROOT, {}).find(r => r.path === "/api/quantdragon");
for (const kind of ["screen", "backtest"]) {
    const req = Object.assign(new EventEmitter(), {
        method: "POST", url: "/api/quantdragon/lab/" + kind,
        headers: { host: "127.0.0.1", "content-type": "application/json" },
        socket: { remoteAddress: "127.0.0.1" }
    });
    process.nextTick(() => {
        const body = { ma_period: 5, out: "reports/pick_v7.json", lab: { out: "reports/pick_v7.json" } };
        req.emit("data", Buffer.from(JSON.stringify(body))); req.emit("end");
    });
    const res = { writeHead(status) { this.status = status; }, end(body) { this.body = body; } };
    await route.handler(req, res);
    if (res.status !== 200) throw Error(res.body);
}
console.log(JSON.stringify(calls));
"""
    result = subprocess.run(
        ["node", "--input-type=module", "-e", program], cwd=ROOT, capture_output=True,
        encoding="utf-8", check=True, timeout=15, env={**os.environ, "QUANT_DRAGON_ROOT": str(tmp_path)},
    )
    screen, backtest = json.loads(result.stdout)
    for args, script, path in [(screen, "pick_lab.py", "reports/_lab_pick.json"),
                               (backtest, "backtest_lab.py", "reports/_lab_bt.json")]:
        assert Path(args[0]).name == script
        assert args.count("--out") == 1 and args[args.index("--out") + 1] == path
        assert "reports/pick_v7.json" not in args
    assert screen[screen.index("--entry-ma") + 1] == "5"
    assert "--ma-period" not in screen
    assert Path(screen[screen.index("--funnel-out") + 1]).name.startswith("quantbox-funnel-")


def test_lab_filter_rejections_are_counted_and_labelled():
    # 核对每个实验过滤分支的 continue 前都登记一次剔除，避免完整漏斗自校验退码 6。
    tree = ast.parse((LAB / "pick_lab.py").read_text(encoding="utf-8"))
    assignments = {node.targets[0].id: node.value for node in ast.walk(tree)
                   if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
    labels = [key.value for key in assignments["_LABELS"].keys]
    order = ast.literal_eval(assignments["_order"])
    assert sorted(labels) == sorted(order) and len(order) == len(set(order))
    expected = {"_tech_keys": "LAB_TECH", "a.turn_min": "LAB_TURN",
                "a.turn_max": "LAB_TURN", "_cand_rr": "LAB_RR"}
    seen = set()
    for branch in ast.walk(tree):
        if not isinstance(branch, ast.If) or not isinstance(branch.body[-1], ast.Continue):
            continue
        for condition, stage in expected.items():
            if condition in ast.unparse(branch.test):
                assert stage in order
                assert [ast.unparse(stmt) for stmt in branch.body[:-1]] == [f"_fn('{stage}', c)"]
                seen.add(condition)
    assert seen == set(expected)
