"""生成现行命令索引。按调用角色分组，不把数据工具解释成日程。"""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "scripts"
INDEX = HERE / "README.md"

PRODUCTION = {
    "a21337": "GH45 计划、晨核及离线核账，与 python -m online 共用入口",
    "feishu_projects": "专用工作簿路由和标识冲突检查",
    "feishu_track_sheet": "读取本机应用凭据和飞书租户令牌",
    "feishu_merged": "独立页签接口和写后回读",
}
OFFLINE = {
    "check_project_isolation": "离线核实版本、源数据、工作簿和模块隔离",
    "gen_scripts_index": "生成本页，--check 只读比较",
    "gen_strategy_tables": "根据配置生成规则表，--check 只读比较",
}


def render():
    lines = [
        "# 命令索引",
        "",
        "由 gen_scripts_index.py 生成。正式任务的运行窗口和参数见[任务交接](../docs/A21337_HARNESS.md)。",
        "以下模块由项目入口按需调用。开发和验收使用[离线检查](../docs/A21337_PRODUCTION.md)。",
        "",
    ]
    for name, group in (("模型与飞书", PRODUCTION), ("离线检查与文档", OFFLINE)):
        lines.extend(["## " + name, ""])
        for key, desc in group.items():
            file = key + ".py"
            if not (HERE / file).is_file():
                raise FileNotFoundError(file)
            lines.append(f"- [{file}]({file}) 用于{desc}。")
        lines.append("")
    lines += [
        "## 数据与独立面板依赖",
        "",
        "以下为保留的数据服务、QuantBox 及其计算依赖。它们不属于 A21337 定时任务，不能提供正式计划、晨核、持仓或版本信息。",
        "",
    ]
    for file in sorted(HERE.glob("*.py")):
        if file.stem not in {*PRODUCTION, *OFFLINE, "__init__"}:
            lines.append(f"- [{file.name}]({file.name})")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = render()
    if args.check:
        if result != INDEX.read_text(encoding="utf8"):
            raise SystemExit("scripts/README.md 与实际脚本不符")
    else:
        INDEX.write_text(result, encoding="utf8", newline="\n")
    print("scripts index OK")
