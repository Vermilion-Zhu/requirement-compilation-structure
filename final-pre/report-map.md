# 期末报告还缺什么

**按 12 月 30 日更新的课程模板，优先核实两次已有 Beta 运行，再补四个项目。** 本地有 Keep、BookStack 的同版本运行，尚未找到 PrestaShop、Stack Overflow、12306、Ctrip 的 Beta 端到端记录。先查团队平台历史，避免重复付费。若前两项可用且平台没有其余记录，需补 4 次；若要统一换包或前两项不属于课程指定版本，则按实际缺口安排，最多重新跑 6 项。失败、超时只要有真实尝试记录就计入，无需为了分数重跑。

按[课程通知](requirements.md)，组长需在 **2027 年 1 月 10 日 23:59:59（北京时间）前**提交。本文替代旧版报告规划。[材料索引](README.md)与 [展示案例](case-study.md)记录的是第 04 轮结束时的快照，其中“第 05 轮尚无实测”已过时。

## 1. 新版要求与最低实验量

核对依据为 `final-pre/course_work_template.zip`，SHA-256 为 `289038fa2d8ee05661c30dfaa066c605cc11266fb96eb8be79858d931bd83d92`。开发工作区中另有旧版同名压缩包。可通过新版含 `chapters/course-baseline.tex`、主表含六组 ARC/Ours 行识别。以下按新版 `main.tex`、`chapters/evaluation.tex`、`chapters/course-baseline.tex` 和 `README_zh.md` 整理。

|内容|新版最低要求|本组下一步|
|---|---|---|
|RQ1 效果和消耗，必做|一个开源基座，六个 Beta 项目各一次端到端生成。逐项报告隐藏测试通过数、分母、比例和全程输入输出 token|补齐六项原始记录、配置和预算，核对两个不同分母|
|ARC 对照，必做|直接引用附录 B 课程组数据，标明来源和已知的模型、预算差异|沿用主表六组双行。无需跑 ARC 或 OpenHands|
|RQ2 案例，必做|从 RQ1 原始日志选 1–2 个案例。出现失败或异常时至少分析一个|第 07 轮若入选，可用下文的刷新修复和内部外部结果偏差，不增加运行|
|RQ3 消融，选做|复用 RQ1 完整方法，去掉或替换一个组件，两个项目各一次|有预算再做。例如仅关闭跨批回归，保留计划、模型、前置义务、输入和预算，报告正负结果|
|其余选做|单项目三次稳定性、更多模型、预算曲线、失败分类|未做就删对应段落、表格和 RQ 条目。旧表中三个模型、三次重复及双人标注均不属于当前必做范围|

课程只要求描述单次观察。不要宣称统计显著、普遍优于 ARC，或依据跨版本涨跌推断某一个组件的因果效果。Competition 可支撑展示和补充讨论，正式报告需明确说明 Beta 的方法、实现和实验结果。

## 2. RQ1 六项目核对表

ARC 行抄自课程附录 B，与模板主表核对一致。Ours 暂按分批 **第 07 轮**列候选，理由是它是本地最新且两个项目能核对为同包的版本。不能在多个轮次中为每项单独挑最高分。`—` 表示当前缺少可报告的完整数值。

|Beta 项目标识|课程 ARC 通过|ARC tokens (M)|本组官方候选|本组完整 tokens (M)|缺口|
|---|---:|---:|---:|---:|---|
|keep|25/32 (78.1%)|43.28|29/33 (87.9%)|—|核对版本、分母和全调用用量|
|bookstack|25/34 (73.5%)|52.47|19/35 (54.3%)|—|同上，保留异常轨迹|
|prestashop|65/86 (75.6%)|134.96|—|—|找回或补一次 Beta 运行|
|stackoverflow|59/77 (76.6%)|118.52|—|—|找回或补一次 Beta 运行|
|12306|80/135 (59.3%)|192.32|—|—|现有 Railway 142 条的非 Beta 记录不能直接采用|
|ctrip|69/125 (55.2%)|233.51|—|—|找回或补一次 Beta 运行|

**先解决可比性。** 现有 Beta 标记的两项都比课程 ARC 多一条测试。项目名相同不足以证明评测集相同。核对提交 ID、赛道、平台版本或日期、公开需求指纹、外测分母及课程方对版本差异的说明。保留双方原始分母，不手动删测或重算成同一分母。若确认属同一课程任务且允许不同评测版本，明确披露差异，避免逐条或严格同条件比较。若现平台始终使用不同分母，先问课程组如何列报，盲目重跑无法消除版本差异。

**再确认运行独立性。** 按 `evaluation.tex`，生成期间只使用公开需求和自建测试，隐藏验收只在生成结束后执行。保留每项独立运行的首次结果。若参考隐藏测试反馈修改了系统，后续结果需另列并标注使用了反馈，不可替代原始记录。逐轮开发史本身不足以判断独立性，需按具体提交核对。

## 3. 已有 Beta 证据和用量缺口

本地原件在开发工作区 `output/plan_batch{轮次}_{项目}_beta/.arc/`，另有 `experiments/lite-batch05.json` 至 `lite-batch07.json` 和 `docs/beta-track-exploration.md` 供交叉核查。这些后续开发产物未随本报告分支提交。下列五次运行均记录 `deepseek-flash`、`low`。相同项目跨轮的 Beta 需求指纹一致，轮次之间框架不同。

|轮次|项目|官方通过|内部最终通过|已记录文本 token 小计|报告中的图片工具调用数|
|---|---|---:|---:|---:|---:|
|05|Keep|15/33|32/33|11,915,401|9|
|06|Keep|28/33|33/33|5,067,584|11|
|06|BookStack|31/35|39/39|4,220,997|7|
|07|Keep|29/33|33/33|2,487,627|4|
|07|BookStack|19/35|35/35|4,591,294|6|

- **通过率** 取 `runner-events.jsonl` 最后的 `Test results parsed` 事件，分母为通过加失败。`react-report.json` 中的 `final_cases` 仅供诊断。两组测试即使数量相同也不能互换。
- **文本小计** 对 `react-submission.json` 的 `test_generation.attempts[*].usage` 和 `plan.usage`，以及 `react-report.json` 的 `usage` 和 `test_reviews[*].usage`，分别求 `prompt_tokens + completion_tokens` 后相加。缓存输入已含在输入量内，推理用量已计入输出。切批首请求、分步实现明细不能再次累加。
- **全程总量** 需要所有调用和重试。第 07 轮两项 `stdout.log` 分别能数出 43 和 63 条带不同调用编号的 `[MODEL CALL] Visual analysis` 记录，远多于工具调用次数。日志未给出其完整 token。优先找平台逐项目 token 总量或模型网关用量，确认是否已含视觉、重试和复核。若已含则直接使用总量，不能再加文本小计。无法补齐时主表标明不可得及原因，将文本小计单列，不能把缺失当零。费用和运行时间可补充，但不能代替 token。附录 B 的 ARC 费用为课程估算值。
- **复现版本** 已核对 `output/plan_batch07_1222_zmr.zip` 中的 148 个框架文件与两项 `framework-manifest.json` 全部一致。发布包 SHA-256 为 `e65b07b150f9352cd84b65c943464026ff14e9e69d018311d7d7ca80f599a44c`。发布清单记录了未提交修改，仅凭 `5018d85` 或本分支合并代码无法复现该包。若采用第 07 轮，保存这份发布包和两项原始日志，补跑沿用同包、同参数并显式选 Beta。
- **预算** `react-session.json` 首条消息的 `budget.initial_steps` 分别为 65、83，`max_steps` 与 `seconds` 均为空。初始轮数不能写成硬上限。向平台记录补查每项的时间或 token 限制、重试和终止原因；若平台不公开则说明。另补基座确切版本、开源检查点对应关系、主要解码参数、视觉模型和服务配置。仅有模型别名和推理档位不足以填写复现附录。

## 4. RQ2 可以直接定位的两个案例

仅当对应运行纳入 RQ1 时使用下面的证据。若替换 RQ1 版本，应从新日志重新取例。

**Keep Beta，REQ-2.4，刷新后是否保留 Trash 视图。** 预期在刷新后立刻验证已删除笔记，再切回 Notes。若测试先重新打开 Trash，就可能掩盖刷新丢失当前视图的缺陷。第 07 轮 `react-report.json → batch_checks` 中，B4 的 `Dismiss deletion notification and retain the note in Trash after reload` 在第 21 步失败。`react-trajectory.jsonl` 第 22 步记录了定位过程。

> Trash view didn't survive reload; persisting the current view/label filter in the URL so reload keeps Trash.

第 23–24 步修改 URL hash 持久化逻辑，第 25 步该用例通过，但另一个清空回收站用例失败。第 27 步 B4 通过，第 41 步内部全量通过。适合作为贯穿案例，展示行为顺序约束怎样帮助发现并修复缺陷。正式写作再摘录 `requirement-contracts.json` 的公开原文、源指针及修复前后检查记录。外部 29/33 不提供该用例单独通过的证明。

**BookStack Beta，内部全过但外部只有 19/35。** 第 07 轮 `react-report.json` 中 `test_reviews` 第 31 步对 REQ-4.1 判为 `TEST_CONFLICT`，`test_conflict_outcomes` 记为 `unresolved`，第 36 步该内部场景已通过。最终内部 35/35。另可用 REQ-4.2 复盘内部检查只在页面上分别找到标题和描述，未充分约束两者是否属于同一对象。对照自建测试和生成页面验证这一假设。不能据汇总分数断定外部 16 条失败均由此引起，也不能把内部诊断当作隐藏测试内容。

## 5. 旧数据、图表和空白表能否复用

按原始 01～04 轮范围，在临时目录重跑[采集脚本](collect.py)与[绘图脚本](draw_charts.py)。8 份 CSV 和 3 份 LaTeX 表的文本均一致，3 张 PNG 逐字节一致。**旧材料能复现，适合作历史分析和补充结果。新版 RQ1 应沿用模板的六组 ARC/Ours 双行主表。**

|原文件|用途和边界|
|---|---|
|[early_submissions](data/early_submissions.csv)、[early_tasks](data/early_tasks.csv)、[early.tex](tables/early.tex)、[早期图](charts/early-bookstack.png)|介绍十三阶段编译器到 Lite 的探索。29 次提交含 8 次零分，30 条已运行任务。原始标记为 Web/Lite，不能直接认定为本次 Beta。表中 Baseline 是历史提交名，引用时改成 Baseline Test，避免与课程 ARC 混淆。|
|[competition_versions](data/competition_versions.csv)、[competition_tasks](data/competition_tasks.csv)、[competition.tex](tables/competition.tex)、[15d 图](charts/competition-15d.png)|展示 Competition 版本演进。15d 公开 472/515、盲测 96/200，总计 568/715。15c 分项由差值反推。与分批 07 的 Beta 结果分表呈现。|
|[batch_runs](data/batch_runs.csv)、[batch_phases](data/batch_phases.csv)、[batches.tex](tables/batches.tex)、[缓存图](charts/batch-cache.png)|01～04 轮 9 次运行和 36 条阶段记录可用于工程迭代。表中 Gen. 为生成秒数，运行表输入输出限实现阶段。03 → 04 同时改动多项，不能当作 RQ3 单组件消融。|
|[义务](data/bookstack_obligations.csv)、[验收记录](data/bookstack_checks.csv)、[原草稿案例](case-study.md)|04 轮 BookStack 的 19 条义务和 84 条执行明细适合说明机制或展示。RQ2 另取 RQ1 同次日志。|
|[fill-in](fill-in/)|可复用 `context.csv`、`models.csv`、`protocols.csv`、`runs.csv` 的字段，按六项目各一行填写。旧预填的 ARC、OpenHands、多模型和重复序号均非待跑清单。`pending.csv` 中第 05 轮已有实测，不能继续按空表判断进度。|

**不要直接在新增产物上覆盖旧快照。** 当前 `collect.py` 搜索 01～05 轮，漏掉 06、07，并从目录名最后一段生成任务名，导致 `keep_beta` 被标成 `Beta`。本次复核限定在旧范围。后续整理新版主表应分列项目、赛道、轮次和发布包指纹，按项目保留原始外测分母、全调用量及证据路径。

**排版检查。** 三张表都是 `booktabs` 的 `tabular` 片段，新版 `main.tex` 已加载该包。例如解压到 `final-pre/report/` 后，可在 `table` 环境中用 `\small\input{../tables/competition}`。本机 MiKTeX 加载完整导言区时缺少 `microtype.sty`。另用基础类、模板栏宽和普通横线试排，单栏宽 234.88 pt，early、batches、competition 分别占 209.31、170.76、149.59 pt，均未越栏。正式字体和完整样式仍须复编。三张中文 PNG 可直接用于展示，英文报告应改用英文图内文字与图注。

## 6. 提交前依次完成

- [ ] **先查后跑。** 核对第 07 轮两项的版本与独立性，查询团队是否另有四项的 Beta 结果。确定统一方法版本后只补缺失项目，保留失败和超时。每项留存项目 ID、提交 ID、日期、需求指纹、发布包、模型参数、限制、终止原因、外测成绩、全调用 token 和 `.arc`。
- [ ] **完成证据表。** 填六组双行，保留课程 ARC 原数并注明来源。核实单次运行的可比范围，记录缺测原因。选定 RQ2 场景，保存原文、失败、动作、复验片段和日志定位。
- [ ] **完成英文正文。** 补题目、短标题、按贡献排序的全体成员和共同贡献说明。摘要写问题、挑战、方法和实测结果。Introduction 交代动机，Motivating Example 用一条需求结合 ARC 论文讨论可能局限，避免虚构 ARC 失败。Methodology 给工作流图或伪代码、义务来源、反馈与停止条件。Evaluation 回答 RQ1、RQ2 并写 Limitations。Related Work 可沿用课程文本，Conclusion 只总结证据支持的发现。保留 Beta 的方法、实现和结果。
- [ ] **完成必需附录。** A 写实现版本、模型检查点、量化、上下文、推理框架、硬件、工具与资源限制，托管平台未披露项如实说明。B 保留课程组基线。C 收齐各组件完整提示词、工具配置、解码参数、预算和停止条件。从实际发布包及日志核对测试生成、规划、实现、视觉分析、复核与裁决等提示，不能只附实现提示词。删除密钥和私人路径。
- [ ] **终稿检查。** 新版正文最多 **10 页**，参考文献和不限页数的附录另计。中文 README 对样式和章节数的描述与实际入口有差异，按 `main.tex` 的 ICML 2027 preprint、六章正文和附录顺序排版。独立 `discussion.tex` 未被加载，将限制写入 Evaluation。删除红色页数说明、必选标记、TODO 和未做的可选部分。补齐本机缺少的宏包后执行 pdfLaTeX → BibTeX → pdfLaTeX 两遍，检查引用、表宽、页数和最终 PDF。
