# 自动化执行记录：A股龙头战法系统每日例行采集与快照

> automation id: `e4f5a7e4-22aa-409d-97a3-acfec2a7ac5c`
> 工作目录：`E:/quant-dragon` ｜ Python：`E:/anaconda3/python.exe`

## 稳定流程（可复用）

1. **确认基准日**：`tushare trade_cal(exchange='SSE')` 取 `is_open=1` 的最大 `cal_date`。严禁用 PandaData `get_last_trade_date`。
2. **消息情报**：`python -m quant.news.pipeline --mode live --date <YYYY-MM-DD>`
   - `news_2026-09-30.jsonl` 是当日累积追加；`news_20260930.jsonl`（无横线）是旧命名。
3. **梯队快照**：`python -m quant.limit_up.engine --date <YYYYMMDD>`
4. **全链路**：`python -m engine.daily_run --date <YYYYMMDD>`（内部含 fallback：当日涨停为 0 时自动回退到前一交易日）
5. **中军扫描**：`python -m quant.limit_up.zhongjun_scan --theme <题材> --date <YYYYMMDD>`

## 关键经验与陷阱

- **Tushare 涨停专题表存在结算延迟**。`limit_list_d` / `kpl_list` 在收盘后的一段时间内仍返回 0 行，而 `daily` / `stock_st` 已就绪。此时引擎产出空梯队、`daily_run` 自动回退到前一交易日、闸门 FAIL。**遇到 0 行先验证同接口前一交易日是否正常**，以区分「结算延迟」与「真无涨停」。
- 可用 `pro.daily` + `stock_basic` + `stock_st` 自行推算涨停做交叉验证（脚本见 `reports/limitup_<date>_derived.json` 的生成逻辑），标注为「非官方口径」。
- `--screenshot` / 长任务：命令一律 `> logs/automation/xxx.log 2>&1` 后 Read，不要套 `| tail`。
- 历史文件不要原地覆盖：先 `cp` 成 `*.pre-<run>run.bak.json` 再重写。

## 执行历史

### 2026-09-30 16:55（基准日 20260930，交易日）
- 基准日确认：`trade_cal` is_open=1；`daily` 5561 条已入库。
- **异常**：`limit_list_d` / `kpl_list` 对 20260930 均返回 0 行（09-29 均为 57 行）→ Tushare 结算延迟。
- 消息：抓 2300 / 新增 1327 / 累计归档 2846 条（窗口 09-29 18:03 → 09-30 16:54）。利好 842 / 中性 1788 / 利空 216。
- 梯队：回退 20260929，51 只涨停，最高 6 板新华传媒（并购重组、文化传媒），状态「龙头独苗」。
- 中军：房地产「中军走强」/ PCB「中军走平」/ 通信「中军温和」/ 分散染料「无数据」。
- **闸门 FAIL**（fail-closed），理由=涨停专题接口对基准日返回 0 行。
- 产出：`reports/daily_20260930.json`、`data/limit_up/ladder_20260930.json`、`data/news/news_2026-09-30.jsonl`、`reports/limitup_20260930_derived.json`。
- **待跟进**：Tushare 结算后需重跑 20260930（engine + daily_run），以获得该日权威梯队。
