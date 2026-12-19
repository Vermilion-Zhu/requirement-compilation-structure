# 期末材料索引

按[课程通知](requirements.md)准备。展示可从 [BookStack 草稿案例与 10 分钟提纲](case-study.md)开始，报告按[模板章节和待补数据](report-map.md)组织。这里保存已有的运行记录、图和表，未测项目留空。

**先分清三组实验。** 早期 Web 和 Lite 用来解释方法如何演变。Competition 的 15d 是单份发布包的八任务结果。分批实验用特定任务逐轮验证控制器。合并后的 `bookstack` 同时提供 15d 路径和 `--plan-batches` 路径，尚未取得集成版本的线上成绩。

|材料|已有结果|可直接使用的文件|
|---|---|---|
|Beta 探索阶段的历史记录|29 条提交，21 条有详情，共 30 条实际执行的任务记录。Web、Lite 分列，原始记录未标明与 Beta 版本的精确对应关系|[提交](data/early_submissions.csv) · [任务](data/early_tasks.csv) · [BookStack Lite 图](charts/early-bookstack.png) · [表](tables/early.tex)|
|Competition Track|10 个版本。15d 常规 472/515，盲测 96/200，合计 568/715，综合得分 97.18|[版本](data/competition_versions.csv) · [八任务](data/competition_tasks.csv) · [图](charts/competition-15d.png) · [表](tables/competition.tex)|
|分批实验|01～04 轮共 9 次。第 04 轮 BookStack 35/35，Keep 32/33，Railway 50/142|[逐次运行](data/batch_runs.csv) · [分阶段用量](data/batch_phases.csv) · [切批图](charts/batch-cache.png) · [表](tables/batches.tex)|
|跨批义务|BookStack 第 04 轮共 19 条，全部绑定。内部验收有 84 条用例执行记录，含失败重试、前序回归和全量复验|[义务](data/bookstack_obligations.csv) · [验收明细](data/bookstack_checks.csv)|

## 数据口径与复核

- **早期记录**来自 [期中成绩导出](../midterm-pre/score/) 和本地 `output/ArcBench_{web,lite}_scores.html`。按赛道和提交时间去重，按 `id` 关联实际执行的任务。8 次零分提交只有历史列表记录，保留零分，未推测失败原因。版本由期中映射及本地压缩包清单补充。提交总分使用整套任务的分母，单任务通过率取该任务的明细。Web Bounded 跑了 6 项，385/515，得分 89.59。07a 仅跑 BookStack，任务 35/35，提交显示 35/515。
- **Competition** 来自[平台成绩转录](../README.md#当前验证范围与正式版成绩)和[版本历史](../CHANGELOG.md)。15d 对应 `7c44e05`，按用例为 79.44%，按所有测试通过才算解决为 2/8。平台耗时 27,905 秒，162.226M tokens，30.2751 元。各任务 token 数已舍入，合计采用平台总数。15c 逐项通过数由 15d 减去变化量反推。15c → 15d 总通过 +11，公开 +15、盲测 −4，其中携程 +17、PrestaShop −5、GitHub −4。同期用量从 117.187M 增至 162.226M，开销从 25.1070 增至 30.2751 元。
- **分批** 固定 `deepseek-flash` 和 `low`。按 `run` 关联两表，`source` 指向运行内的 `.arc`。官方结果取 `runner-events.jsonl` 的最后一次解析记录。内部状态、实现轮次和用量取 `react-report.json`。总生成耗时取 `react-submission.json`，已含实现阶段。它和平台全程耗时的边界不同。第 01 轮 BookStack 内部通过，官方 29/35。第 02 轮 Keep 内部失败，官方 33/33。
- **缓存与费用** 运行表的输入、输出和 `cache_pct` 仅统计实现会话，`transition_cache_pct` 仅统计切批后首请求，按输入 token 加权。第 03 轮来自[历史重建](../experiments/lite-batch-baseline.json)，01、02 轮此项留空。阶段表的 `records` 是日志条目数，实现阶段为一条汇总，复核用量单列。不要把实现汇总、切批子集或复核明细重复计费。人民币费用以账单为准。
- **未测数据** 统一在 [fill-in](fill-in/) 维护。空值表示缺少证据或未测，0 表示确有记录的零值。第 05 轮仅有发布包和[离线回放](../REACT_HANDOFF.md#第-05-轮实现与验证边界)，不纳入平台结果。

## 更新材料

在 `bookstack` 工作树根目录运行。原开发工作树的 `output` 未随 Git 复制，参数指向保留 HTML、版本包和各轮运行目录的原件。使用 Python 3.11 或更新版本，重绘需要 Pillow 与微软雅黑。

```powershell
python -B final-pre/collect.py "D:/workspace/SoftWareEngineering/requirement-compilation-structure/output"
python -B final-pre/draw_charts.py
```

采集器使用期中解析器和当前仓库的历史表，会覆盖 `data/` 和 `tables/` 中的同名导出。内置条数与总和检查针对本次快照，原表结构或历史范围改变时应先复核。重绘仅需 CSV。两者都不会覆盖 `fill-in/`。CSV 采用带 BOM 的 UTF-8，图为 1920 × 1080。LaTeX 表只有 `tabular` 部分，导入方式见[报告索引](report-map.md)。
