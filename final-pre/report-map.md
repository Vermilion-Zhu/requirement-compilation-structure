# Course Work Template 取材与缺口

以本地 `course_work_template.zip` 的 `main.tex`、`README_zh.md` 和 `chapters/*.tex` 为准。按照[通知](requirements.md)，最终报告需讨论 Beta 的方法、实现和实验结果。报告由组长在 **2027 年 1 月 10 日 23:59:59（北京时间）前**发至通知所列邮箱。以下是取材建议，空白表格均放在 [fill-in](fill-in/)。

## 按模板组织

|章节|可用材料|仍需确认|
|---|---|---|
|Introduction|从“完整流程能否工作”切入。以同一用户、同一本书、两个草稿入口说明跨步骤依赖|题名、作者、分工与要主张的贡献|
|Motivating Example|[BookStack 的 REQ-6.1](case-study.md)，展示原文指针、B2/B4 → B5 和编辑器定位失败|若要比较纯 Agent，补同任务、同预算失败轨迹|
|Related Work|按需求编译、通用软件工程 Agent、基于测试的修复组织。由模板中的 ARC 与 OpenHands 参考项起查|核对原论文、版本和适用范围，文献条目待确认|
|Methodology|[需求契约和冻结验收](../README.md)及[分批控制器](../infrastructure/react_agent/batch_control.py)。流程图标注划批、证据传递、失败反馈、暂缓恢复、终止条件。贯穿同一草稿案例|用公式或伪代码界定绑定、回归选择和放行条件|
|Implementation Details|[早期十三阶段框架](../midterm-pre/development-history.md)、[15d 默认路径](../infrastructure/react_agent/)、[分批路径](../infrastructure/react_agent/planned/)。注明命令、版本、工具权限及运行预算|三组模型与环境、种子、超时和重试配置|
|Evaluation|分列早期探索、Competition 版本实测、分批机制验证及待补的受控实验。按下文 RQ1–3 组织|Beta 对应关系、同条件基线、独立重复、消融|
|Discussion|结合 [Railway 冲突](case-study.md)、Keep 验收偏差和 15d 盲测回落。披露固定任务反复迭代、部分提交、用量边界和样本量带来的局限|标注一致性、外推边界、未解决的失败|
|Conclusion|概括已经观察到的前置行为传递、切批缓存和公开任务表现|待正式实验完成后再写因果或稳定性结论|

## Beta 探索应保留哪些细节

1. **方法**　早期框架按 schema、读写义务、API、UI 中间表示、触发器、端到端验收分层生成和修复。局部产物可分别通过检查，用户实际操作仍可能卡在名称、页面入口、导航作用域等细节。可引用[期中复盘](../midterm-pre/development-history.md)中 M8–M10 入口和探针实验。
2. **实现**　Lite 将需求原文、来源和显式 UI 约束编译成契约，预先冻结浏览器测试。同一个实现会话按构建、启动、浏览器失败证据跨层修改。后续分批实验把提供方行为、消费方和可回放场景显式关联。区分早期分层读写义务和后期跨批用户行为，两者出现在不同版本。
3. **早期实测**　[任务明细](data/early_tasks.csv)中，BookStack Lite 从 First 的 16.7% 到 Semantics 的 91.7%，IR amended 回落到 25%。Breadcrumb 和 Light 均达到 100%，耗时从 4,265 秒降至 596 秒，token 从 2.883M 降至 568,103。Keep Lite 的 Entry Route and Probes 为 63.6%、7,445 秒，05b 为 100%、392 秒。
4. **保留反例**　BookStack Web 的 Bounded、07a、07b 分别为 77.1%、100%、82.9%，耗时 1,577、786、1,143 秒。名称含 Obligations 的 07b 没有延续 07a 的满分。参阅[期中对照](../midterm-pre/submission-data-analysis.md)。早期记录写明 Web/Lite，等 Beta 对应版本确认后再填写正式 Beta 结果。不能把不同赛道、任务分母或跨版本轨迹拼成独立重复。

## 评估表怎样补

记录未知数时保持单元格为空。为每个数保留提交记录或日志路径。预填的 M1–M3、方法名、预算点和候选消融行只是实验设计，未产生结果。

- **公共条件**　在 [context](fill-in/context.csv) 记录 Beta 版本或提交、赛道映射、任务选择与排除规则、评价流程、超时计分和署名。在 [models](fill-in/models.csv) 填模板要求的至少三种开源基座，记录检查点、量化、上下文、推理框架、硬件和解码参数。在 [protocols](fill-in/protocols.csv) 固定 ARC、OpenHands、本方法的版本、输入、工具和预算，说明差异。已有分批实验固定模型，不能替代多模型比较。
- **RQ1 效果**　[runs](fill-in/runs.csv) 为一个任务预留 3 个模型 × 3 个方法 × 3 次独立运行。每个任务和配置复制一组，预算允许时扩至 5 次。以模型、方法、任务、配置和序号标识运行，保留失败和超时，统计所有调用及重试的输入、输出和墙钟秒数。测试通过数除以测试总数为用例通过率，全通过任务数除以任务数为解决率。说明汇总权重和任务级置信区间算法。
- **RQ1 稳定性**　在 [stability](fill-in/stability.csv) 按同配置前 1、3、5 次独立运行填写。只用已有次数，分任务计算通过率标准差。pass@k 表示至少一次全过的任务比例，pass^k 表示每次都全过的任务比例。Selected 的挑选规则不能使用外部评测答案。
- **RQ1 失败分析**　[failures](fill-in/failures.csv) 的七类仅为模板示例。先试标并冻结定义，再由两人独立填 [annotations](fill-in/annotations.csv)，每次失败定一个主因，记录分歧裁决和一致性。按方法分别用失败次数作分母，注明抽样规则与代表任务。
- **RQ2 成本**　在 [budgets](fill-in/budgets.csv) 为同一模型、方法和任务集增添多个预算点，横轴为平均总 token，纵轴为解决率。比较同预算表现、达到目标的预算和 Pareto 前沿。缓存率只解释输入复用，不能代替费用或解决率曲线。
- **RQ3 验证与消融**　可检验“跨批复查能否在当前批通过时识别前置行为破坏”。控制需求、冻结用例、模型、修复预算，记录仅回归失败、修复成功、新增失败和最终外部得分。在 [ablations](fill-in/ablations.csv) 记录一次只改一个组件的结果。候选项包括移除回归、修改切批上下文策略、关闭暂缓。第 03 和 04 轮同时改变多项策略，不能当作单组件消融。
- **后续运行**　[pending](fill-in/pending.csv) 单列分批 05 和合并版本的两种入口。注明发布包、运行环境和原始证据。区分冻结前修正、暂缓、恢复与最终失败。

## 后续编译

压缩包在本机 `final-pre/`，沿用仓库忽略规则。解压至 `final-pre/report/` 后以其中的 `main.tex` 为入口。使用英文正文和 ICML 2027 preprint 样式，正文最多 8 页，参考文献、Impact Statement、附录另计。模板已加载 booktabs。在对应章节中可引用下表，另两份可替换为 `early` 和 `batches`。三张 PNG 供中文展示，英文论文需改为英文图注与图内文字。

```tex
\begin{table}[t]
  \centering
  \caption{Passed tests per task on the Competition Track. The 15c counts are reconstructed from reported changes.}
  \label{tab:competition}
  \small
  \input{../tables/competition}
\end{table}
```

后续用本地 MiKTeX 在解压目录执行 pdfLaTeX、BibTeX、两遍 pdfLaTeX。提交前替换示例正文、图表、署名与占位引用，检查正文页数、交叉引用、溢出和 PDF 显示。
