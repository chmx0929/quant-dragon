# 每周一 09:15 六环节差距扫描（只读）

## 运行记录

### 2026-11-09（首次运行，无上周基线）
- 执行 `scripts/org_status.py`，产出 artifacts/org_status.json。
- **核心发现：扫描器自身失效**。`org_status.py` 读取 `scripts/institutional_model.py`（不存在），
  真实文件在 `research/institutional/institutional_model.py` ⇒ `_read` 静默返回 ""，
  purge/embargo/top-n/ind-cap/fusion 五项全部假阴性。
  另：候选数依赖 `artifacts/_relaxed.log` / `_top5.log`，两文件均不存在 ⇒ 恒为「—」。
  另：判定方式是「字符串存在性」而非「有效值」，修好路径后会反过来高报（top-n 有参数但 default=1）。
- 建议动作 1（Meta）：修 `scripts/org_status.py` 检测层 + 主文件缺失时 fail-closed。
- 建议动作 2（Validation）：把 `--seeds` 多 seed 落进 institutional_model.py（现仅 random_state=7 固定），
  文档 P0-1 的「embargo」部分已实现（L746 默认 3 天，实测零边际），本周不做。
- 未建议：Alpha 中性化（实测 −21.6%）、Synthesis（等权已最优）、Execution（N/A）。

## 下次运行要点
- 先看 org_status.py 的路径/判定是否已被修复，再判断表格可信；未修则重复本结论，勿当作新变化。
- 与上周对比时以 artifacts/org_status.json 的 ours/gap 字段做 diff。
