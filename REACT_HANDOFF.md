# 轻量网站 Agent 阶段交接

更新于 2026-11-15。用户继续整理实验分支的 README、版本和送测候选包。

## 开发位置和交付目标

最终交付是 ArcBench Agent 源码 ZIP。平台输入任意网站需求，框架自动生成应用和测试。
用户强调少修改、正确完成、跨任务适用，以及分钟级反馈。测试期望须来自源需求。

- 当前开发目录为 E:/D-download/se/team-requirement-compiler-react，分支 experiment/react-lite。
- 旧框架目录为 E:/D-download/se/team-requirement-compiler，分支 chore/agent-cleanup，39eae6b。
- 两个 worktree 共享 Git 对象和远程配置，源码工作区独立。
- upstream 为 https://github.com/Vermilion-Zhu/requirement-compilation-structure.git。
- origin 仍保存旧 fork，推送显式使用 upstream。
- 新实验用当前目录的 output。早期实验和预算脚本保留在旧目录的 output/react-experiment。
- Python 为 E:/D-download/se/lab6/leader-framework/.venv/Scripts/python.exe。
- 设置 PYTHONPATH 为当前开发目录。TEMP/TMP 使用 output/merge-check/tmp。
- 已有 Playwright CLI 为 E:/D-download/se/lab5/validation/bookstack-home-output/node_modules/@playwright/test/cli.js。
- 本地浏览器使用 channel=chrome。Linux、平台 Chromium 和云端运行仍待验证。

源码入口默认 staged。scripts/package.py --engine react 生成的包通过 agent-release.json
选择轻量引擎。后续送测包按 output/releases/Lite 用途 YYYYMMDD dzs.zip 命名，展示版本使用 Lite 前缀。
末节记录发布规则和验证结果位置。26fb48d 与 671be45 包供历史对照。

## 框架当前状态

requirements.py 保留完整源文档、未知字段、引用与指纹，角色声明只做部分词法索引。
runner.py 使用单个追加式 ReAct 会话，执行文件、进程、图像和 verify 工具。
submission.py 当前默认生成分批 typed plan，再编译固定 Playwright 后端、冻结、收集和执行。
分批仅收窄 implementation_ids，保留完整原始契约和 UI 上下文，以提供跨需求前置流程。
恢复会话先由控制器验收，有冻结测试时空 actions 也触发实际验证。

现有 acceptance.py 可以直接生成普通 Playwright TypeScript。本轮增加可选 implementation_ids，
沿用完整上下文，并在调用模型前拒绝空、重复和未知 ID。输出 case 越界会在写入前被拒绝。
增加通用提示，明确本批输出范围，以及动态 status 内容应依据原文。
这条普通 Playwright 路径仍处于实验阶段，尚未替换送测默认流程。

固定 typed 后端每例启动独立应用和数据库。普通 Playwright 实验共享一轮新服务，
浏览器身份使用独立 context，数据通过唯一值和 UI 前置流程隔离。比较时须记录此差异。
测试文件和清单有指纹校验。引用存在和用例收集通过，仍需继续检查逐条语义覆盖。

尚未集成按需测试切片、实现文件冻结、上下文压缩和七区域平台追溯。
工具路径检查无法代替操作系统沙箱。

## Git 检查点

- 513b5fa，首个轻量 ReAct 原型。
- 671be45，自动 typed tests、隔离、运行指纹和送测入口。
- 1985aac，分批测试和显式表单标签约定。
- 2a7a00c，完整分批上下文和恢复前验收。
- 9119d9f，保留 StackOverflow 首轮失败证据。
- ef9bc33，唯一邮箱保形，支持 ${unique} 位置模板。
- bce96bd，记录邮箱和动态状态断言缺陷。
- e4dc952，删除 visible 对 status 文字的隐式等值要求，保留显式内容断言，兼容旧 step-level within 并拒绝冲突/未知选项。

继续时用 git log 和 git status 核对本说明之后的提交。

## 输入和已验证结果

源包为 D:/download/se/arcbench-arc-bench-lite-requirements.zip，E: 有同名副本。
75 个文件已展开至 E:/D-download/se/arcbench-requirements-lite，指纹在 .source-archive.json。
Keep 为 6 项需求/11 场景，BookStack Lite 为 8/12，StackOverflow 为 17/27，
PrestaShop 为 19/32，12306 为 31/49，Ctrip 为 32/50。后三项尚未真实模型生成。

| 实验 | 耗时和状态 | 自动测试 | 外部测试 |
| --- | --- | --- | --- |
| Keep v6-auto | 225.7 秒，应用阶段 148.5 秒 | 11/11 | 11/11 |
| BookStack Lite v3-auto 首轮 | 369.6 秒，应用阶段 330.1 秒 | 12/12 | 10/12 |
| StackOverflow 首轮 | 总时限 900 秒，TIME_LIMIT | 27 例编译完成，应用未完成验收 | 尚无外部套件 |
| StackOverflow status-v3 修复后检查 | 修复运行 TIME_LIMIT，检查独立执行 | 20 通过、1 失败、6 未执行 | 尚无外部套件 |

BookStack 恢复修复已暴露外部测试，不能视为首次未见测试成绩。预填 textarea 的隐式
label 在本地 Chrome 下存在 exact getByLabel 兼容差异，显式 htmlFor/id 修复后通过。
外部套件保存在 arcbench-local-replay/imports。Keep 套件独立来源尚未进一步核实。
BookStack Lite 的 12 场景与完整任务 35 场景分别记录。

StackOverflow 原测试唯一值追加破坏邮箱格式，模型随后放宽应用校验，失败样本已保留。
后端还把 Title character count 的 accessible name 当成可见正文，错误拒绝数值状态。
修复后 status-v3 校准计划手动补了一条长度断言，属于人工校准，旧冻结版本继续保留。
修复运行 9 个循环约 361.6 秒，TIME_LIMIT。之后真实检查为 20/1/6，失败源于测试
把父问题和答案的 Score 混为全页唯一字段，应先修测试。应用源码由模型修订。
旧计划中依赖隐式 status 文字断言的覆盖情况仍需复核。

## 普通 Playwright 可行性实验

独立需求复核记录在当前 output/react-experiment/stackoverflow-plan-independent-review。
复核只接收源需求和测试，无应用源码/运行结果。27 条发现的原文引用已逐字核对，
各条判断仍需审阅。已确认缺口包括声望增减、合法的隐藏或禁用替代、身份和 UI 前置流程。
Typed DSL 缺少基线捕获、相对计算和合法替代分支，继续添加操作码会扩大维护范围。
因此复用已有 acceptance.py 试验直接生成普通 Playwright。

- 全任务直接生成 v1 在 24,000 输出 token 截断，推理占 20,882，未得到可用套件。
- focused-v2 只选 REQ-3.6 和 REQ-4.2，reasoning=none，18.531 秒，2 例成功收集。
- v2 独立源文/代码复核确认声望读取缺少等待，以及父问题分数依赖 DOM 顺序。
- focused-v3 在约 19.468 秒生成并收集 2 例，修正了声望轮询，但通过原始 aria-label
  识别答案。最小浏览器校准中 aria-label 命名通过，aria-labelledby 命名失败。
- focused-v4 超范围生成其他需求，被 case 校验拒绝，未写入可执行套件。
  原始结果位于旧实验根 focused-v4-rejected-proposal.json，调用原始响应也已保存。
- 本批两次修订已结束。没有把这些候选测试交给应用 Agent 修复，也没有新的应用通过率。
- 小范围、reasoning=none 和额外反馈同时变化，18 秒结果尚无法用于格式速度的因果比较。

v3 脚本首次读错前一版目录，在模型调用前退出，已纠正。校准首次缺 PYTHONPATH，
补齐后实际执行。框架测试首次用了不适用的模块导入命令，已改 discover 完整重跑。

关键实验文件位于当前 worktree 的 output。

- stackoverflow-v3-postrepair-check.json，20/1/6 检查。
- stackoverflow-playwright-focused-v2-summary.json 和 focused-v3-summary.json。
- react-experiment/stackoverflow-playwright-focused-v2-review/review.json。
- score-scope-calibration-summary.json，两种命名的实际浏览器校准，1 通过/1 失败。
- stackoverflow-playwright-focused-v4-generation.log，越界拒绝日志。
- react-resume-framework-tests.log、react-resume-plan-tests.log 和 react-resume-plan-live-tests.log。

## 模型授权和累计预算

用户授权通过现有 DEEPSEEK_API_KEY 向官方接口发送需求、提示、参考图及应用源码，
本阶段累计费用不超过人民币 5 元。所有实验复用旧目录 output/react-experiment 下的
api_budget.py 和 deepseek-budget-5cny.json。禁止重置账本或并发运行付费进程。

截至本轮 91 次调用，账本估算 0.226200828 美元。预算守卫累计上限 0.60 美元，
请求前按高峰未缓存价格和最多 24,000 输出 token 预留，成功后按 usage 更新。
失败保留预留。辅助预算文件位于 ignored output。后续模型原始响应保存于 deepseek-responses。
价格依据 https://api-docs.deepseek.com/quick_start/pricing/ 。

设置 OPENAI_API_KEY 为进程现有 DEEPSEEK_API_KEY，OPENAI_BASE_URL=https://api.deepseek.com，
MODEL=deepseek-flash，按试验明确指定 MODEL_REASONING。图像调用同样设置官方配置。
当前 worktree 无 .env。旧 .env 中平台额度已耗尽，不要复用。不要打印密钥。
子应用和工具进程会清除 OPENAI_API_KEY、VISUAL_API_KEY、DEEPSEEK_API_KEY。

## 后续优先级

1. 先解决测试输出范围和对象归属的一般约束，再进行下一批候选生成。
2. 将普通 Playwright 与 typed plan 在相同需求、推理档位、预算和隔离条件下对照，
   同时检查漏断言和误拒合法实现。保留失败样本，限制复核/修订次数。
3. 根据证据决定是否减少 typed DSL。避免为每个网站增加专用操作码或手写正式用例。
4. 保留自动生成后真正执行的检查，继续测试其他 Lite 项目的可迁移性。
5. 通过后重新打包，验证固定入口、文件指纹、凭据排除及平台运行环境。

Windows Chrome 本地测试无法验证 Linux 部署。WSL E 盘挂载曾报 E_ACCESSDENIED，
Docker daemon 当前不可用，环境修复未纳入此任务。

## 本轮回归检查

53 项框架和入口测试通过，日志为 output/react-resume-framework-tests.log。
后端 18 项离线检查通过，其中 4 项实时浏览器检查默认跳过。
启用浏览器后的首轮有 7 个子项失败，均报告外层 CHECK_TIMEOUT，涉及 2 个测试方法。
本地辅助脚本将外层进程期限从 45 秒增至 120 秒，保留原业务断言和 Playwright
用例期限，重跑这 2 个方法通过。实际含 9 个浏览器场景检查，见
output/react-resume-browser-deadline-retry.log。生产期限未作调整。
原首轮日志 output/react-resume-plan-live-tests.log 保留。预算守卫离线检查通过。

用户需求 ZIP 包含 6 份 requirements.yaml 和 69 张参考图。文字验收场景嵌在 YAML
的 scenarios/Given/When/Then 中。当前 Playwright 文件由测试编译器生成。
.source-archive.json 是本地展开时追加的指纹文件。外部回放测试来自单独保存的目录。

## 2026-11-15 后续核验与候选包

本轮没有修改正式执行代码。分批范围修正后的 native v5 在 20.922 秒生成两例并收集，
TypeScript 检查检出 HELPEFUL_USER 导入拼写错误。独立复核的 4 条发现中一条原文
引用校验失败，一条内容重复。人工接受前两条有效发现后只做了一轮修正。
v6 在 17.5 秒生成两例，收集及 TypeScript 检查通过。父问题分数仍用 DOM 顺序，
合法嵌套/同级布局四例校准为 2 通过/2 失败。已有应用对照为 1 通过/1 失败，失败在
答案 Author 区域。原文对答案 Author 的具体 role 不够明确，该失败归因保留待定。
应用未接收这些候选测试的修复指令。

原 status-v3 冻结测试以 maxFailures=0 跑完，结果 21 通过、6 失败、0 跳过，
Playwright 约 240.7 秒。三个失败来自全页同名标题或 Score 定位。一个评论导航用例
把 Questions feed 的 button 声明用于 Search results 的 link。两个评论用例在
Question post 内找不到 Add a comment，应用将 Comments 放在其同级，而 REQ-5.2
明确规定 within Question post。两例的前置创建身份另有遗漏，仍需同时复核。
这次检查未修改应用，原先 20/1/6 的记录保留。结果在
output/stackoverflow-status-v3-all-cases-check.json。

完整需求载荷审计在 output/react-contract-payload-audit.json。UI 索引占输入约
10–22%，完整原始条款占多数。该审计没有裁剪运行上下文。

新候选源码包为当前目录 output/releases/compiler-react-26fb48d-20261115.zip。
473,209 字节，SHA256 为 964461554cf7cace9a0c13516627f9bf950044cb8a2af79e0fccd4896cddab2d。
源码提交 26fb48dd98eec718fe19772178a5eb4c07dc1d86，打包时工作区干净，engine=react。
205 个文件指纹、路径边界、凭据和输出排除检查通过。解压入口默认选 react，
编译器调用使用 mock 验证接线。解压框架对已有 Keep 应用真实构建并跑过外部 11/11。
该检查零模型调用，属于已有应用回归。验证记录为
output/react-26fb48d-release-validation.json 和 output/react-26fb48d-export-control.json。
已有 test_package_release.py 一项通过。包内源码尚未通过 Linux/Chromium 云端实测。

累计账本 94 次调用、估算 0.240728088 美元，沿用原 5 元授权和 0.60 美元守卫上限。
本轮付费和浏览器检查进程均已结束。后续可从当前初步原型继续做跨任务推广。

## 0.1.0a1 发布整理

用户要求整理实验分支 README、解释框架思想与相对原框架的细节和成效，并提供送测包。
README 已改为中文分支说明，含架构图、十三阶段职责映射、模块位置、逐版变化、
真实结果、失败归因、运行命令和后续优化事项。

正式发布版本复用 pyproject.toml 的 project.version，首个编号为 0.1.0a1，
uv.lock 的本地项目版本同步。scripts/package.py 自动将版本写入 agent-release.json。
Git 标签采用 react-v0.1.0a1。用户指定送测 ZIP 使用 用途 YYYYMMDD dzs.zip，当前为 Lightweight ReAct 20261115 dzs.zip。
历史实验目录继续沿用原命名，源码用 Git 提交和内容指纹定位。

本轮执行逻辑的变化集中在发布清单版本字段，网站生成引擎使用当前 typed-plan 流程。
本轮 53 项框架/入口回归和 2 项打包回归日志分别在
output/release-0.1.0a1-framework-tests.log 与 output/release-0.1.0a1-package-tests.log。
实际发布 ZIP、SHA256、清单和导出入口核对结果写入
output/releases/react-0.1.0a1-validation.json。平台 Linux/Chromium 实测待补充。


## 用户修正后的验证约定与平台失败

用户明确要求修复 Agent 框架，并要求以从零生成的应用验证效果。此前把暴露外部测试后的旧应用恢复修复结果放入框架成效表，口径不当，已撤下该行。相关过程保留为诊断记录。

本次平台 run 为 7557958c3fd3，BookStack Lite，输入语义指纹与先前输入一致。平台运行约 5 分 42 秒，应用内验收报告 12/12，用户提供的外部结果 6/12。生成包位于 D:/download/se/7557958c3fd3-template.zip，解压及复现记录位于当前 output/bookstack-platform-20261115。源码显示 Edit 和 New Page 使用链接，外部用例要求 button，正进行原包本地复现。生成应用源码仅用于只读诊断，后续修复落实到框架，从原始需求重新生成验证。


## 0.1.0a2 从零生成与固定外部验收

本次用户强调只修复框架，撤下把外部测试暴露后的旧应用修复成绩当作框架能力的做法。
平台生成包 7557958c3fd3 的 140 个框架文件与 0.1.0a1 发布包逐项一致。
原包本地外部测试精确复现 6 通过/6 失败，三个 Edit 和三个 New Page 均为 link/button 差异。
生成应用源码在诊断前后的哈希一致。

框架提交 1b576d530616ddc96bf9fd6791a6d91606d55792 增加 workflow_controls 默认语义，
未指定角色的创建和编辑等工作流动作采用原生按钮，显式角色和允许替代形式优先。
测试编译显式使用同一 website_defaults。BrowserSuite 支持指定每例期限，外部本次为10秒。
新增 scripts/evaluate_react.py，要求新输出目录，生成结束后执行固定外部测试，
自测通过而外部失败时整轮失败。56 项框架和入口回归通过。

新一轮从原始 BookStack Lite 需求和空脚手架生成，完整框架自动完成16个实现循环。
模型为 DeepSeek 官方 deepseek-flash，test/implementation reasoning 均为 low。
生成约574.016秒，应用阶段504.781秒，含外部验收总计628.719秒。
自生成冻结测试12/12，生成结束后固定外部12/12，0跳过、0失败、0flaky。
外部测试未传给生成模型；原包和本轮产物保留。

本轮新应用源码14个文件在外部检查前后哈希一致。完整报告为
output/bookstack-platform-20261115/fresh-workflow-controls-v1.evaluation.json。
该应用的框架源码指纹为46079623ea41b6a79e851a3b6ae07cf7495899477c9186c5d33f5cde6e5f5166。
本轮新增DS估算0.027854712美元，累计114次、0.2685828美元，原5元累计预算继续有效。

本轮自测仍把原文允许button/link的页面条目收窄为link，导致生成器额外改写一次合法实现。
这一点作为测试语义和成本问题保留，后续优化需从框架处理。0.1.0a2平台回送待验证。
候选ZIP按用户规则命名 Workflow Controls and Evaluation 20261115 dzs.zip，
版本、提交和指纹核对结果保存于 output/releases/workflow-controls-0.1.0a2-validation.json。


## Lite 命名约定

用户已将0.1.0a2送测包的用途改为light并交组长送测，要求后续版本统一有lite类标识。
统一展示为 Lite，后续版本名称如 Lite 0.1.0a3，ZIP 按 Lite 用途 YYYYMMDD dzs.zip。
后续 Git 标签采用 lite-v0.1.0a3 形式，数值版本继续由 pyproject.toml 管理。
历史react-v标签和已发布包通过原有提交、版本与文件指纹定位。

## 完整版需求包核对（2026-11-15）

用户提供 D:/download/se/arcbench-arc-bench-web-requirements.zip，已单独展开到
E:/D-download/se/arcbench-requirements-web-20261115，保留原包并记录SHA256。
六项需求的解析内容均与旧 arcbench-requirements 目录不同，后续完整任务使用新目录。
其中 BookStack 与平台运行88fe25811895包内的原始需求内容一致。
统计报告位于当前 output/full-requirements-audit-20261115.json。
实现需求数/场景数分别为 Keep 16/33，BookStack 24/35，StackOverflow 52/66，
PrestaShop 55/86，12306 93/142，Ctrip 97/152，共165张参考图。
2R+S仅为待校准的初始循环估算公式，不能把估算值直接当作固定截断规则。
预算/重试重构已实现，main.py交接退出码修复包含对应回归测试。

## Lite 0.1.0a3 完整 BookStack 验证

默认移除900秒/40循环硬截断，初始循环以2R+S估算，有文件实际变更或验收进展时续期。
显式REACT_TIME_BUDGET/REACT_MAX_STEPS仍生效。文本请求300秒、图像120秒，临时错误最多重试两次。
安装600秒，普通命令300秒，生成测试用例30+2×动作数秒，浏览器动作10秒。
图像分析在同轮按内容哈希复用，需求中的异步完成状态与导航定位范围加入测试编译提示。
已有应用交给平台评测时保留内部真实状态，避免内部超时直接阻止第三阶段。

本轮使用新完整BookStack输入，从空目录生成，产物output/bookstack-full-policy-a3-fresh。
自生成冻结测试35/35，0跳过，19个实现循环，整轮1191.219秒，应用阶段1010.265秒。
测试编译3个批次共168.875秒，依赖安装175.391秒，图像调用0次，传输重试0次。
第一次验收2过1失败32未执行，失败为测试额外要求原生checkbox具有aria-checked属性，Agent自动补充后通过。
测试状态断言的语义仍有精简空间。完整平台35条可执行脚本尚未取得，当前35/35为自测成绩。
需求文本35条场景齐全，已按各需求核对生成用例数量，后续无需等待额外脚本才能继续开发。
框架源码指纹872e3160df26a44f414b901a94db0f724fb2e27e81fefe7991997eccddfad449。
DS新增22次调用、0.099275316美元，累计136次、0.367858116美元，原累计5元预算继续有效。
离线回归82项，其中4项实时浏览器检查单独开启。浏览器语义变异检查通过，数据隔离检查复跑通过。
首次浏览器回归的外层进程期限45/60秒不足，按多用例期限及报告开销改为90/180秒，保留原失败记录。

完整产物补跑已有Lite外部12条为9过3失败0跳过，应用源码前后哈希一致。
3条失败都在页面编辑器placeholder定位，Lite原文明确also exposed with those placeholders，
完整任务改为Page title与Write your page content here...的role=textbox声明，未重复placeholder文字约束。
属于跨输入版本诊断，保留原始成绩，未对生成应用追加人工修改。
报告output/bookstack-full-policy-a3-external-subset.json。完整平台35条验收仍待重新送测。

## Lite 0.1.0a4 绝对循环上限

用户要求增加宽松的代码硬限制，并明确本次跳过本地验收。
默认绝对上限max(120,4R+2S)，完整BookStack为166轮。
runner每轮先检查硬上限，续期也截断到硬上限，报告保存absolute_max_steps。
显式REACT_MAX_STEPS替换默认上限，模型无法通过返回动作修改控制器上限。
本次未运行模型或本地验收，0.1.0a3的35/35保留原版本归属。

## Lite 0.1.0a5 模板预言初步修复（2026-11-16）

用户要求借鉴三篇论文思想做初步修改，工作区候选版本更新为0.1.0a5。
功能改动仅在test_plan.py和plan_runtime.ts，另有对应回归、README及版本元数据。
新增目标级bindings，描述性名称槽可显式映射到用例变量，Python/TS均识别带空格、Unicode、连字符的槽。
缺失变量、未知绑定、格式错误在编译时拒绝，自动容器继承目标绑定，旧式标识符槽继续按同名变量解析。
新增测试先观察到red（4个测试方法，9项子用例失败、2项错误），修复后相关回归90项中85过5跳过。
新增实时浏览器方法单独执行通过，10个对照中7个合法页面判断通过、3个字面占位符错误页面判断失败。
单次DeepSeek官方请求从原始完整需求生成REQ-5.6测试，模型使用5处显式绑定。
首次检查脚本误把单需求方案直接交给要求全覆盖的compile_plan，被完整性校验拒绝。
随后复用同一响应，与既有a3测试计划的其余34条合并，35条编译与收集通过，没有再次调用模型。
该模型检查只验证计划格式和收集，没有执行网站行为，也没有修改生成应用。
新增调用137估算0.010276236美元，累计0.378134352美元，5元累计守卫继续有效。
相关记录在output/testing-research-20261116/close-reading/的template-*.log和model-bindings-check/report.json。
完整生成、平台验收及其余页面相关失败尚待验证。
2026-11-16按用户要求保存a5提交并准备送测包Lite Template Binding 20261116 dzs.zip，使用react默认入口。

## Lite 05b 日志修订与后续规划（2026-11-16）

用户将0.1.0a5称为05a，将其日志修订称为05b。05b采用PEP 440版本0.1.0a5.post1，
pyproject.toml与uv.lock同步。相对05a的运行代码差异只有model_io.py，模型输入摘要和预览
只列最近两条消息并显示历史总数，完整请求继续写入审计日志。对应日志回归20项通过，
测试中的交互终端场景需TERM=xterm；原TERM=dumb环境的动画测试失败已单独核对。
05a的功能是描述性名称模板绑定与校验，相关探针用于离线验证。

后续待实施规划分三步，先保护冻结测试并提供控制器管理的定向验收，再增加带原文依据的
需求到断言映射，最后用合法变体、需求违例变体及固定任务衡量净收益。
相关代码尚未实施。本地反例确认run子进程能写入文件工具限制之外的一次性测试文件，
且同身份只读属性不足以形成隔离。Linux方案需覆盖安装、构建、命令、应用及其子进程，
并保护冻结目录及父目录。WSL在挂载ext4.vhdx时E_ACCESSDENIED，Linux隔离尚待实测。
自然语言目标抽取完整性仍需验证，模型声明covers与来源存在均不能单独证明覆盖完整。
研究与探针在output/constraint-isolation-research-20261116/，主vault已有对应笔记。

Stack a4运行e005dcbe4665的诊断已按用户提供的官方断言重新核对。六项可在原始应用、
逐例新库上复现，REQ-6.4仍待完整函数与当时trace。原先把评测后导出库的测试记录归因
为交付前调试污染的结论已撤回，禁止据此新增数据库清理或重置。权威复核记录为
output/stackoverflow-platform-a4/Stack-a4官方断言复核.md，25项应用源码及构建文件与原ZIP哈希一致。
六项分别为品牌可见文本、资料字段精确文本、Viewed与头像语义、edited反馈、匿名评论入口、
投票父问题标题。第102步向冻结目录写入复现脚本、第118步TEST_SUITE_CHANGED有直接轨迹依据。
BookStack a5模板修复的6项针对性测试本次复核通过，完整平台收益仍待验证。

05b送测包为output/releases/Lite 05b Log Preview 20261116 dzs.zip，react入口。
本次发布校验覆盖源码差异、引擎、版本、文件哈希和忽略规则。
