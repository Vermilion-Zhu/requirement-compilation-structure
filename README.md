# Requirement Compiler Lite

本地 `bookstack` 集成了两种 Lite 运行方式。默认 `--engine react` 沿用 15d，追加 `--plan-batches` 启用第 05 轮的分批控制器。二者共享需求编译、模型传输和工作区工具，各自使用配套的测试编译器和验收调度。下列 15d 成绩属于原发布包，集成版本尚未送测。

本分支面向 ArcBench 网站生成任务，将 `requirements.yaml`、Given/When/Then 验收场景和参考图转换为 React + Express + SQLite 应用。当前 Agent 发布基线为 **Lite 15d（`0.1.0a15.post3`）**，对应里程碑标签 `lite-v0.1.0a15.post3`、开发与送测分支 `experiment/react-lite`。

轻量引擎采用保留完整原文的需求契约、独立生成并冻结的浏览器测试计划、单会话 ReAct 实现循环、受控修复调度、共享数据库连续回放以及双稳态边界契约终审。本文档汇总系统设计、最新平台实测成绩、与原十三阶段框架的差异、模块职责及运行发布方式。版本逐代变更见 [更新日志](CHANGELOG.md)，日常接续指引见 [交接说明](REACT_HANDOFF.md)，早期原型基线对照见 [实验记录](REACT_EXPERIMENT.md)。

## 当前验证范围与正式版成绩

截至 **Lite 15d（`7c44e05`，2026-12-15）**，离线框架单元测试回归 219 项全过（含 32 项实机浏览器用例离线跳过），平台 **ArcBench 正式版八项**（6 项公开常规 + 2 项竞赛盲测，共 715 条用例）实测成绩为：

- **总通过率**：**`568 / 715`（`79.4%`）**，总得分 **`97.18`**
- **常规六项**：**`472 / 515`（`91.65%`）**
- **竞赛盲测两项**：**`96 / 200`（`48.0%`）**
- **总开销与耗时**：Tokens `162.226M`，模型开销 `30.2751 CNY`，总运行时间 `465m 5s`
- **阶段目标**：单份通用发布包达到 **`>= 644 / 715`（`90.0%`）**（当前尚差 `76` 条）

### Lite 15d 分任务成绩表（2026-12-15 平台实测）

| 任务 | 类型 | 通过 / 总数 | 测试通过率 | 功能完成率 | 得分 | Tokens | 开销 | 较 15c 变化 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 铁路订票 (`12306`) | 常规 | `130 / 142` | `91.5%` | `89.2%` | `114.41` | `23.696M` | `5.5972 CNY` | `+1` |
| BookStack 知识库 | 常规 | `35 / 35` | `100.0%` | `100.0%` | `125.73` | `2.496M` | `1.4188 CNY` | `0` |
| 携程旅行服务 (`ctrip`) | 常规 | `138 / 152` | `90.8%` | `87.6%` | `117.82` | `23.560M` | `4.0736 CNY` | `+17` |
| 个人笔记 (`keep`) | 常规 | `33 / 33` | `100.0%` | `100.0%` | `125.60` | `1.836M` | `1.3511 CNY` | `0` |
| PrestaShop 网上商城 | 常规 | `74 / 86` | `86.0%` | `78.2%` | `106.99` | `18.074M` | `3.3515 CNY` | `-5` |
| Stack Overflow 开发者问答 | 常规 | `62 / 67` | `92.5%` | `92.3%` | `112.09` | `17.237M` | `3.6482 CNY` | `+2` |
| GitHub Collaboration Platform | 竞赛盲测 | `41 / 100` | `41.0%` | `31.9%` | `47.36` | `20.385M` | `3.8739 CNY` | `-4` |
| Spreadsheet Workspace | 竞赛盲测 | `55 / 100` | `55.0%` | `33.3%` | `61.71` | `54.943M` | `6.9607 CNY` | `0` |

### 正式版八项迭代趋势（`10a` – `15d`）

> 历史成绩均按当次平台正式版记录与官方分母反推核算，完整单轮详情见 [更新日志](CHANGELOG.md)。

| 版本 | 公开六项 (`/515`) | 盲测两项 (`/200`) | 总通过 (`/715`) | 总通过率 | 平台总得分 / 开销 |
| --- | ---: | ---: | ---: | ---: | --- |
| `10a` | `432` | `99` | `531` | `74.3%` | — |
| `10b` | `405` | `118` | `523` | `73.1%` | — |
| `11a` | `427` | `98` | `525` | `73.4%` | — |
| `12a` | `419` | `66` | `485` | `67.8%` | — |
| `12g` | `408` | `90` | `498` | `69.7%` | — |
| `14a` | `415` | `103` | `518` | `72.4%` | — |
| `14d` | `413` | `100` | `513` | `71.7%` | — |
| `15a` | `403` | `95` | `498` | `69.7%` | 得分 `83.75` / `176.998M` / `31.5139 CNY` |
| `15c` | `457` | `100` | `557` | `77.9%` | 得分 `96.91` / `117.187M` / `25.1070 CNY` |
| **`15d`** | **`472`** | **`96`** | **`568`** | **`79.4%`** | **得分 `97.18` / `162.226M` / `30.2751 CNY`** |

## 设计目标与取舍

### 减少串行模型往返

原编译器依次设计数据库、义务、API、UI 和触发器，再分别验证和修复。轻量引擎直接使用原有全栈脚手架，由同一个实现会话完成跨层编辑，工具结果继续追加到会话中。一个响应可以批量读取或修改多个相关文件。

独立测试在实现前生成。实现 Agent 通过 `verify` 获得构建、启动和浏览器失败信息，控制器根据实际执行结果决定运行状态与修复队列。恢复会话时，控制器先检查当前应用，给后续修复提供新的失败证据。

### 保留需求中的明确约束

需求编译保存原文、层级、未知元数据、图片材料、来源指针和内容指纹。默认声明填补未明确的属性，显式需求具有优先级。

UI 索引抽取带角色标注的名称，并识别部分明确的容器关系；未命名导航归属与显式作用域通过 `within` 约束与局部区域归因严格校验。可访问名称、可见正文、动态数值和子动作分别检查，并在构建期通过 Vite 字段分隔插件处理同记录显式分隔符的独立字段文本定位。

### 将测试期望与应用实现分开生成

测试生成只读取源需求和材料契约。测试清单保存用例标题、需求来源和文件指纹，控制器检查实际收集到的用例。实现阶段写入应用目录，验收代码保存在独立的证据目录。

对散文类或高密度复合规则需求，分批器自动按高密度权重拆分，生成涵盖持久化正向、派生计算与拒绝越权的多职责用例；同一来源下部分通过部分被拒时，保留合格用例并用剩余补编额度恢复同源缺口。

### 采用网站任务所需的固定技术栈

脚手架使用 React、Express 和 SQLite，浏览器执行使用 Playwright。实现可同时修改数据库、服务和界面，平台需要的部署文件由项目模板提供。框架复用仓库现有模型传输、项目初始化、材料读取和进程管理。

### 用运行记录管理失败和成本

默认依据实现需求数 R 和场景数 S，以 `max(1, 2R+S)` 计算初始实现轮次（高密度散文模块按 `effective_scenarios` 对齐），并在取得文件变更或验收进展时续期至初始轮次的 1.5 倍（上限 `max(120, 4R+2S)`）。显式设置 `REACT_MAX_STEPS` 时按指定轮次运行。`REACT_TIME_BUDGET` 可为测试生成、收集和实现设置共享期限。

单次文本请求超时为 300 秒，图像请求为 120 秒，连接错误和临时服务错误最多重试两次，等待 1 秒、2 秒并尊重 `Retry-After`。重试受显式整轮期限约束。命令上限 300 秒，依赖安装 600 秒，应用启动等待 60 秒。生成测试按 `30+2×动作数` 秒设置用例期限，单个浏览器动作上限 10 秒。同一轮相同图片复用分析结果。

入口检测到可运行应用时会交给平台评测，同时保留内部失败状态和报告。自生成测试通过情况与平台正式成绩分别记录。

## 框架结构

### 原结构与现结构横向对比

比较基线为 `39eae6b`，当前候选结构为 **Lite 15d (`0.1.0a15.post3`)**。两侧接收相同形式的原始需求、验收场景与参考图。

```mermaid
flowchart LR
    subgraph original["原结构 · 十三阶段编译 (39eae6b)"]
        direction TB
        O1["00–01 工程与需求<br/>初始化 · 需求探索"]
        O2["02–05 数据层<br/>Schema · 读写义务 · SQL · 种子"]
        O3["06–08 后端<br/>API 契约 · 前置/后置条件 · 后端 TDD"]
        O4["09–11 界面与触发器<br/>UI 设计 · UI 实现 · 交互计划"]
        O5["12 前端 TDD 与 E2E<br/>生成测试 · 实现交互 · 验证"]
        O6["应用与阶段报告<br/>保存各层中间产物和失败记录"]
        O1 --> O2 --> O3 --> O4 --> O5 --> O6
        O3 -->|阶段内修复与复验| O3
        O5 -->|阶段内修复与复验| O5
    end
    subgraph lightweight["现结构 · Lite 15d (0.1.0a15.post3)"]
        direction TB
        N1["完整需求契约与高密度分批<br/>原文 · 来源指针 · UI 声明 · 图片索引"]
        N2["独立生成结构化验收计划<br/>DSL 定位/计数/视口/表格 · 同源补编"]
        N3["控制器编译与冻结<br/>校验 · 冲突角色去重 · 收集 · 指纹冻结"]
        N4["单会话实现与受控修复调度<br/>FIFO 队列 · 2 槽回归守卫 · 回滚延后"]
        N5["多层次 verify<br/>Vite 字段插件 · 逐例私有库 · 共享库与跟进 · 终审探针"]
        N6["应用与验收证据<br/>执行状态 · 用例结果 · 轨迹 · 单调回滚护盾"]
        N1 --> N2 --> N3 --> N4 --> N5
        N5 -->|双稳态终审与全量通过| N6
        N5 -->|失败定位与守卫诊断| N4
    end
    original ~~~ lightweight
    classDef previous fill:#fff3e8,stroke:#b57b4b,color:#35291f
    classDef current fill:#eaf4ee,stroke:#54846a,color:#19372a
    class O1,O2,O3,O4,O5,O6 previous
    class N1,N2,N3,N4,N5,N6 current
```

- 原结构按数据层、后端、UI 和触发器传递中间契约，各阶段执行自己的生成、检查与修复。
- 当前结构先准备并冻结独立验收，由单会话实现完成跨层修改，并结合修复调度、共享库连续回放与契约终审收敛交付质量。

### Lite 15d 核心流程与新增机制

```mermaid
flowchart LR
    R["原始需求、验收场景、参考图"] --> C["来源关联契约与高密度拆分"]
    C --> T["分批生成结构化测试计划与同源补编"]
    T --> F["校验、冲突去重、编译与冻结"]
    F --> A["单会话 ReAct 实现"]
    A --> V["Vite 构建、逐例私有库与受控修复调度"]
    V -->|失败反馈与守卫诊断| A
    V -->|全过或停滞缺口| S["共享库连续回放与有界跟进"]
    S --> Q["双稳态 CONTRACT_AUDIT_REQUIRED 终审"]
    Q -->|单调通过护盾确认| O["交付应用与完整运行证据"]
    C -.-> N["普通 Playwright 测试生成实验"]
```

虚线部分记录本地研究路径，当前送测默认走结构化测试计划（实线流程）。相对早期 `0.1.0a5` 版本，当前 **Lite 15d** 已集成以下核心机制：

1. **分批与散文高密度拆分**：无显式 `scenarios` 的模块在分批时按至少 2 场景权重划分并生成多职责用例（正向持久化、派生计算、拒绝/越权不变），同批保留完整上下文、保留同源合格用例并对被拒用例执行受控补编。
2. **增强版结构化测试 DSL**：支持精确角色与区域 `within` 定位、描述性名称模板 `bindings`、`${unique}` 保形变量、`remember_number`/`number_delta`（整数基线差值）、`remember_count`/`count_delta`（负例集合计数不变与稳定性等待）、`viewport`/`in_viewport`/`focused`（视口与键盘焦点）、`grid`/`gridcell`（表格编辑）、以及同路径冲突按钮/链接角色显式去重；构建期由 `record_fields.ts` 自动拆分同一记录内显式分隔符（`·`、`•`、`→`、`—`、`|`）连接的独立 `{obj.field}`。
3. **受控修复调度（`acceptance_schedule.py`）**：首轮全抽样覆盖、FIFO 修复队列、2 槽历史通过守卫 + `impact_guard`（单调性回滚护盾与具体破坏守卫诊断）、连续 4 次 `rolled_back` 自动延后上限，以及连续全量中断后优先探查未覆盖窗口。
4. **共享数据库连续回放与有界下游跟进**：逐例私有库全过或满足子集阈值时，复用同一套冻结用例在单共享库连续执行；同序全量共享复验显示多条不同来源场景均推进至同一更晚失败步时，触发最多 2 轮有界二次跟进并保留基线快照回滚护盾。
5. **双稳态边界终审（`CONTRACT_AUDIT_REQUIRED` + `spec_oracle.py`）**：在 `ACCEPTANCE_PASSED` 或存在真实缺口的 `VERIFICATION_STALLED` 边界激活一次终审，配套免配置 Node + Playwright 探针底座 `scripts/_arc_oracle_harness.mjs` 与 `baseline_passing <= candidate_passing` 单调回滚保护。

### 一轮运行的具体步骤

1. 读取完整源 YAML，建立需求契约、来源指针、UI 声明和输入指纹。
2. 准备独立的 Node Playwright 运行器；新脚手架 `frontend/vite.config.ts` 按需注入构建期字段分隔预转换插件。
3. 按实现需求与高密度散文权重分批（默认目标每批 12 场景）生成结构化测试计划，执行格式、来源与绑定校验、同源缺口补编、编译收集并冻结测试指纹。
4. 初始化应用并启动单会话实现 Agent；模型批量使用文件、进程和图像工具实现跨层功能，`verify` 在每例私有数据库环境下执行受控抽样、修复调度与回归守卫检查。
5. 达到全过或子集阈值后在单个共享数据库中连续复验，必要时触发有界下游跟进，再于双稳态边界执行带单调通过集护盾的契约终审，最终输出运行报告与交付产物。

## 相对原十三阶段框架的变化

比较基线为 `39eae6b`，该检查点已合入此前的清理和 Keep/UI 工作。轻量引擎核心代码集中在 `infrastructure/react_agent/`。

### 原有阶段与轻量路径的职责对应

| 原阶段 | 原职责 | 轻量路径的处理方式 |
| --- | --- | --- |
| 00 | 项目初始化 | 复用原有 React/Express/SQLite 模板与初始化函数，并按需注入 Vite 字段插件 |
| 01 | 需求探索 | 确定性读取原文、层级、材料和来源指纹，按需触发高密度拆分 |
| 02 | 数据库 Schema 设计 | 实现会话按完整用户流程设计并编辑数据库 |
| 03 | 推断数据库义务 | 明确条款由源契约和验收场景传给实现与测试 |
| 04 | 校验数据库义务 | 在逐例私有库及共享库连续用户流程中检查结果 |
| 05 | 数据库实现 | 与服务、UI 一起跨层实现和构建 |
| 06 | API 设计 | 实现会话按需要设计服务接口 |
| 07 | API 契约检查 | 浏览器验收检查用户可观察结果，终审可使用 Playwright + Express 探针辅助 |
| 08 | 后端 TDD 实现 | 实现会话完成后端，使用整条应用链路反馈修复 |
| 09 | UI 设计 | 直接依据条款、角色名称和参考图实现界面 |
| 10 | UI 实现 | 与交互和服务连接一起编辑，配合语义容器与视口约束 |
| 11 | 前端触发器设计 | 同一实现会话完成用户动作、状态和数据连接 |
| 12 | 前端 TDD 和 E2E | 独立测试提前生成并冻结，通过调度队列、共享库复验与终审验证 |

### 执行和约束的具体差异

| 方面 | 原框架 | 当前轻量引擎（Lite 15d） |
| --- | --- | --- |
| 调度 | 13 个顺序 pass，各自含任务循环 | 分批冻结测试 + 单会话实现 + FIFO 修复队列与 2 槽回归守卫 |
| 中间表示 | Schema、读写义务、SQL、API P/Q、UI IR、触发器计划 | 原文契约、UI 词法索引、结构化验收计划 |
| 编辑范围 | 阶段和任务管理的写入范围 | 应用内跨层批量编辑，终审带快照单调回滚保护 |
| 上下文 | 阶段载荷、发现和检索反馈 | 原文契约、需求摘录、动作/观察历史与守卫回滚诊断 |
| 测试构造 | 领域内分阶段生成、审查、修复 | 实现前独立生成并冻结浏览器验收，保留同源补编 |
| 用例数据 | 由领域实现与测试流程管理 | 逐例私有数据库隔离 + 单共享库连续回放与二次跟进 |
| 恢复 | 原阶段检查点和产物 | 输入指纹校验、会话恢复、控制器先验收与未覆盖窗口优先探查 |
| 完成判定 | 阶段状态汇总 | 逐例构建/启动/验收 + 共享复验 + `CONTRACT_AUDIT_REQUIRED` 终审 |

```bash
git diff --stat 39eae6b..experiment/react-lite
git log --oneline 39eae6b..experiment/react-lite
```

### 文件与实现位置

| 文件 | 具体职责 |
| --- | --- |
| [main.py](main.py) | `staged/react` 入口选择，读取发布清单默认引擎，兼容平台路径环境变量 |
| [requirements.py](infrastructure/react_agent/requirements.py) | 原文契约、来源指针、层级、材料、UI 声明和默认解释 |
| [submission.py](infrastructure/react_agent/submission.py) | 浏览器准备、高密度分批、同源补编、统一期限、收集和实现接线 |
| [test_plan.py](infrastructure/react_agent/test_plan.py) | 测试计划提示、格式/绑定/范围校验、冲突角色去重、名称解释与编译 |
| [plan_runtime.ts](infrastructure/react_agent/plan_runtime.ts) | 确定性执行动作和断言，支持整数差值、计数不变、视口焦点、表格与精确语义定位 |
| [application_fixture.ts](infrastructure/react_agent/application_fixture.ts) | 每例私有数据库、共享连续回放服务、健康检查与进程清理 |
| [record_fields.ts](infrastructure/react_agent/record_fields.ts) | 构建期 Vite 字段分隔预转换插件，拆分显式分隔符字段并保护货币/范围/标题与交互角色 |
| [acceptance_schedule.py](infrastructure/react_agent/acceptance_schedule.py) | 首轮全抽样、FIFO 修复队列、2 槽回归守卫、回滚延后上限与共享下游跟进判定 |
| [spec_oracle.py](infrastructure/react_agent/spec_oracle.py) | 终审免配置 Playwright + Express 探针底座（`scripts/_arc_oracle_harness.mjs`）生成 |
| [runner.py](infrastructure/react_agent/runner.py) | 单会话循环、受控修复、共享回放、双稳态 `CONTRACT_AUDIT_REQUIRED` 终审与快照回滚 |
| [prompt.py](infrastructure/react_agent/prompt.py) | 网站实现规范、领域计算要求、防隐藏既有记录约束、工具协议与验证要求 |
| [tools.py](infrastructure/react_agent/tools.py) | 列目录、分段读取、写入、唯一替换和参数数组命令 |
| [verification.py](infrastructure/react_agent/verification.py) | Playwright 收集/执行、错误分类、局部 DOM 告警归因、需求结果及冻结指纹检查 |
| [browser_tools.py](infrastructure/react_agent/browser_tools.py) | 准备 `@playwright/test@1.55.0` 和浏览器 |
| [provenance.py](infrastructure/react_agent/provenance.py) | 框架源码、基础提示、Git 与导出环境的内容身份 |
| [acceptance.py](infrastructure/react_agent/acceptance.py) | 普通 Playwright 源码生成实验，支持指定需求范围并保留完整上下文 |
| [scripts/evaluate_react.py](scripts/evaluate_react.py) | 从原始需求生成新应用，生成结束后执行固定外部套件并保存完整结果 |
| [scripts/package.py](scripts/package.py) | 依照 Git 忽略规则打包，记录版本、引擎、提交和文件指纹 |
| [test_react_agent.py](tests/test_react_agent.py) | 实现循环、工具、来源、恢复、终审与普通测试批次的框架回归 |
| [test_acceptance_schedule.py](tests/test_acceptance_schedule.py) | 修复调度队列、守卫回滚诊断、延后上限与共享下游跟进回归测试 |
| [test_react_submission.py](tests/test_react_submission.py) | 自动测试编译、高密度分批、同源补编、共享期限与平台入口回归 |
| [test_browser_plans.py](tests/test_browser_plans.py) | 测试后端、语义变体、状态数值、计数不变、视口表格与数据隔离回归 |
| [test_package_release.py](tests/test_package_release.py) | 发布版本、引擎、字节指纹和凭据排除回归 |

`infrastructure/compiler.py` 和 `infrastructure/stages/passes/` 继续保留原有十三阶段引擎；模型传输复用 `infrastructure/shared/models/`，进程管理复用 `infrastructure/utils/processes.py`。

## 迭代里程碑与主要发现

按版本阶段的摘要如下，逐版详细说明与实验参数请查阅 [更新日志](CHANGELOG.md)：

- **`0.1.0a1` – `05b`（原型与结构化基础）**：确立单会话 ReAct 循环与独立冻结 Playwright 后端；引入模板变量槽 `bindings`、`${unique}` 邮箱保形及 `visible` 解耦，在 `BookStack` 完整版自测达到 `35/35`。
- **`06` – `09g`（多任务对照与回归保护）**：在六项常规任务验证分批上下文、显式标签关联与区域提示，针对共享入口保护和可见文字精度定位开展同轨迹回放，识别测试编译器与模型波动瓶颈。
- **`10a` – `11a`（全量八项竞赛上台与命名区域约束）**：正式接入 ArcBench 八项评测（常规 + 两项盲测）；引入命名区域作用域规范与修复优先级梳理，`10a`（`531/715`）与 `11a`（`525/715`）稳态提升公开六项。
- **`12a` – `13e`（盲测攻坚、状态数值、视口与共享库回放）**：整合区域局部 DOM 归因、`remember_number`/`number_delta`、`viewport`/`in_viewport`/`focused`、`grid`/`gridcell`、首轮全抽样与未编译场景交接、未命名导航 `within` 归属校验与共享库连续回放。
- **`14a` – `14d`（通用整合与双边界终审）**：散文高密度自动拆分、连续 4 次回滚延后上限、`ACCEPTANCE_PASSED` / 缺口 `VERIFICATION_STALLED` 双边界 `CONTRACT_AUDIT_REQUIRED` 与 `spec_oracle.py` 探针底座、`14a` 达到 `518/715`。
- **`15a` – `15d`（验收一致性、字段插件与共享下游跟进）**：实现修复时附带需求原文归属与单行可见正文检查（`15c` 跃升至 `557/715`）；`15d` 新增 `record_fields.ts` 字段分隔 Vite 插件、`remember_count`/`count_delta` 与共享下游二次跟进，八项正式版推进至 **`568/715`（`79.4%`，常规 `472/515` = `91.65%`）**。

## 已知限制与下一轮优化

基于 **Lite 15d** 正式版数据及 `12306`、`PrestaShop` 原包离线复盘确认的瓶颈如下：

| 问题 | 当前实测事实 | 下一轮优化方向（`15e` 候选） |
| --- | --- | --- |
| 盲测覆盖与长尾瓶颈 | `GitHub 41/100`（`57m` 早停）与 `Spreadsheet 55/100`（`54.94M` 高耗）合计仅 `96/200`，距 `644/715` 仍差 `76` 条 | 提升高密度规则拆分与未覆盖窗口探查效率，加强交互/公式类终端行为约束 |
| `visibleInteger` 过严与运行时小缺陷 | `PrestaShop` 唯一卡死点 `REQ-2.3` 因 `"Showing 1-12 of 19 item(s)"` 含多整数致 `remember_number` 报错停滞；`12306` `REQ-8.4` 倒计时被改写；`plan_runtime.ts` 存在 `describeStep` 丢 `press` 键名与 `either_action` 未定义 `navigationRoles` | 兼容复合计数/时间展示下的数值提取与判定，修复 `describeStep`、`either_action` 及浮动 `gridcell` 写值 |
| 共享下游聚合键过细 | `12306` 4 条 `G1001` 多行冲突失败因触发动作与路径微差被 `shared_progress()` 拆为 4 个单元素组，未触发 `15d` 共享跟进 | 放宽 `shared_progress()` 对同类记录冲突的聚合同步判定 |
| 补编与终审缺口漏报 | 单场景模块被拒同源用例未保留跟踪；`VERIFICATION_STALLED` 下终审受 `has_gaps` 门槛约束且 `unchecked_ui_declarations[:20]` 易被首屏样板占满 | 修复单场景补编保留逻辑，改进 `build_contract_audit()` 覆盖统计与停滞终审触发条件 |
| 成本与超时重试波动 | `12306` 第 11 步触发 `300.04s` `APITimeoutError` 留下 ~`319k` 账外重试 Token，且未命中缓存输入增幅明显 | 控制无效长回合试修停损并降低高步数重放上下文抖动 |

## 环境与运行

需要 Python 3.11+、Node.js 22.12+、npm 和 uv，工具应位于 `PATH`。依赖 `better-sqlite3` 在缺少预编译产物时需要原生编译工具（Windows 需 VS Build Tools C++，macOS 需 Xcode CLT，Linux 需 Python/make/C++）。

```bash
uv sync
```

PowerShell / bash 创建本地配置文件后填入 `OPENAI_API_KEY`、`OPENAI_BASE_URL`、`MODEL` 及对应 `VISUAL_*` 配置（平台运行由平台注入环境变量覆盖）：

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

### 轻量网站生成

```bash
uv run main.py input --output-dir outputs/demo --engine react
```

PowerShell 可复用已有 Node Playwright CLI 与浏览器通道：

```powershell
$env:REACT_PLAYWRIGHT_CLI='C:/path/to/node_modules/@playwright/test/cli.js'
$env:REACT_BROWSER_CHANNEL='msedge'
uv run main.py input --output-dir outputs/demo --engine react
```

### 实现计划与分批验收（实验）

Lite 使用一套冻结验收套件，在单会话内实现。实验模式用一次规划请求划分批次，并从需求步骤中的显式 `\ref[requirement](...)` 选择跨批前置行为。
例如，BookStack 的草稿删除批次依赖前序批次允许登录用户保存自己拥有的草稿，并从所属书籍的 `Page list` 重新打开草稿。
每条 obligation 包含原文指针、提供和消费需求、对应批次、可观察行为，以及能定位到提供方具体场景的冻结用例（如有）。规划只接收需求契约和用例清单。模型规划失败时，确定性分组仍会附上跨批原文引用，供实现 Agent 查阅。

```powershell
uv run main.py input --output-dir outputs/demo --engine react --plan-batches
# 或
$env:REACT_PLAN_BATCHES='1'
uv run main.py input --output-dir outputs/demo --engine react
```

首条消息包含首批及其祖先的契约、全局 UI 声明与默认约定、其他需求摘要和首批义务。切批只在下一条工具观察中追加 `batch_transition`，其中 `current_batch` 指定当前批，`additional_contracts` 补齐尚未发送的原文，`incoming_obligations` 交接前置行为和证据。已发消息保持不变，使后续请求可以复用已有前缀。实际命中量取决于服务端。

规划可给出提供方的 `provider_scenario` 原始 ID 或场景指针。控制器在对应需求的冻结清单中校验场景出处和标题。缺少标题时，只有指定场景唯一命中用例，或提供方只有一个场景且唯一命中，才自动绑定。标题与场景冲突、来源过宽或分支不明时保留义务和 `binding` 原因。只有实际执行的匹配用例能更新 `last_evidence`。

`verify` 检查当前批用例，并在同一次构建和浏览器验收中加入最多两条前序回归。优先复验失败的用例，再检查缺少证据或应用已变化的用例。同一应用指纹下已有通过证据的用例会跳过此次前序回归。前序回归失败会返回关联 obligation 和原文指针，当前批不能记为通过。

优先直接调用 `verify`，遇到具体失败再补针对性检查。分批模式下，手动 `npm run build`、批次验收和全量验收共享本次运行的成功构建。复用前核对应用指纹和前后端 `dist` 内容。根目录或 `scripts/` 中按 `check.mjs`、`check2.mts`、`check-b3.mjs` 等约定命名的临时诊断脚本不参与应用指纹。每次验收仍启动服务、检查健康端点并运行所选用例。

浏览器计划在冻结前校正同类记录变量与所属区域的错配，以及可唯一定位到刚出现的反馈容器的同名操作。复选框可用 `check=checked` 和布尔值检查状态。编译器拒绝精确文本与断言值的确定性矛盾，也拒绝连续断言中已经确认命中多项的单元素定位。校验失败沿用原有的一次重新生成机会。重复记录可用 `{"role":"article","has":{"text":"D2001"}}` 限定所属容器，再在该容器上检查等待时间。

分批模式下，同一用例在同一阶段连续两次真实断言失败，触发只读复核。复核只接收原始需求契约、冻结用例和相关 UI 声明，结论需有原文引用。每个用例至多一次，整轮上限为场景数除以 25 向上取整，最少 2 次，最多 8 次。每次最多 45 秒且不超过剩余时间的四分之一，不足 5 秒跳过。复核结论不能直接改变冻结测试或验收结果。

#### 第 05 轮的批次暂缓与恢复

1. 当前应用指纹和选择的用例均未变化时，重复请求会返回上次断言失败的证据。构建失败、环境异常和冻结套件变动不能作为暂缓依据。
2. 模型可单独提交 `{"tool":"defer_batch","reason":"TEST_CONFLICT","requirements":["REQ-4.1"],"evidence_steps":[106,108],"summary":"原始行为与断言的冲突"}`，原因也可为 `NO_PROGRESS`。控制器校验失败归属、源码指纹、最新步骤及关联证据。需要有同一用例重复失败或至少六轮停滞的记录。
3. 真实断言失败后，应用未变且连续两次空回复会自动暂缓。停滞六轮提醒，十轮暂缓。反复修改仍无改善的验收也有十次上限。分批自动扩轮只看最近 20 轮的批次通过及验收进展，显式轮次和时间上限继续生效。
4. 暂缓批次记为 `DEFERRED`。只有相关 obligation 均绑定且在当前应用指纹下通过时，下游才能使用该前置批次的部分成果。依赖不满足时标记 `BLOCKED`，优先推进其他可执行批次。
5. 没有可直接执行的批次时，优先恢复阻塞较多下游的批次。每个暂缓批次最多恢复一次，最多六轮。调度结束后完整运行冻结套件并收集所有失败。已知问题仍未解决或全量修复停滞时返回 `PARTIAL`，保留实际验收结果和可运行应用。恢复结束仍无法正常构建或验收时记录 `RECOVERY_FAILED`。时间或轮次耗尽仍可导致提前终止。

主要诊断字段位于 `OUTPUT/.arc/` 下。

| 文件 | 重点字段 |
| --- | --- |
| `implementation-plan.json` | 批次、义务、冻结用例与 `binding` 绑定结果 |
| `react-report.json` | `batch_metrics` 中各批耗时与用量、`first_request_usage` 中首个有效模型回复的用量。`transition_cache` 只汇总会话内切批后的首请求，按输入 token 加权计算 `hit_rate`，单列 `zero_hits` 和 `missing_usage` |
| `react-report.json` | `builds.executed/reused`、`batch_checks` 的选中和暂缓回归、`regression_only_failures`、义务最近证据。`test_reviews` 单列复核用量和耗时，复核耗时已计入 `tool_seconds` |
| `react-report.json` | `batch_events` 记录进入、阻塞、暂缓、恢复和证据步骤。`scheduling` 汇总覆盖率、历史暂缓和阻塞、恢复成功、停滞轮次、避免的重复验收、策略阈值及扩轮记录。`final_cases` 保存最近一次全量用例状态 |
| `react-submission.json` | `test_generation.semantic_corrections` 和 `semantic_conflicts` 保存冻结前修正和拦截。`plan` 保存规划耗时、用量和 `bindings` 分布。运行结束同步 `scheduling` |

实战使用 BookStack、Keep 和 Railway，固定 `deepseek-flash` 与推理档位。发布包可用 `uv run python scripts/package.py --engine react --plan-batches` 将开关写入 `agent-release.json`。

#### 实验数据

[第 03、04 轮基线](experiments/lite-batch-baseline.json) 保存五份实战数据。平台评测结束并取回产物后，可在仓库根目录按同一口径导出下一轮。

```powershell
uv run python scripts/summarize_batch_runs.py output/plan_batch05_bookstack output/plan_batch05_keep output/plan_batch05_railway -o experiments/lite-batch05.json
```

脚本只读输入目录。官方成绩来自 `.arc/runner-events.jsonl`，缺失时保留空值。内部用例通过和进入批次的覆盖率单独统计。第 03 轮切批缓存用量由历史轨迹重建，标有 `reconstructed`。输入、输出和缓存按测试生成、规划、实现及复核分开统计。耗时已包含在总生成用时内。汇总不估算实际账单，保留原始产物以便核查。

### 原十三阶段入口与启动产物

```bash
uv run playwright install chromium
uv run main.py input --output-dir outputs/staged-demo --engine staged
```

启动生成应用（默认 `http://localhost:3000`）：

```bash
cd outputs/demo
npm run db:init
npm run build
npm start
```

### 恢复实现会话

```bash
uv run python -m infrastructure.react_agent.runner input -o outputs/demo --resume --skip-install --acceptance-dir PATH_TO_FROZEN_TESTS --playwright-cli PATH_TO_PLAYWRIGHT_CLI --browser-channel msedge
```

## 运行记录与状态

| 位置 | 内容 |
| --- | --- |
| `OUTPUT/.arc/react-submission.json` | 自动测试准备、总耗时和最终状态 |
| `OUTPUT/.arc/react-report.json` | 实现循环、模型/工具时间、usage、共享复验与终审状态 |
| `OUTPUT/.arc/react-trajectory.jsonl` | 动作、观察、守卫回滚和修复轨迹 |
| `OUTPUT/.arc/react-session.json` | 恢复所需会话 |
| `OUTPUT/.arc/requirements.json` | 原始结构化需求 |
| `OUTPUT/.arc/requirement-contracts.json` | 需求索引、UI 声明和来源 |
| `OUTPUT/.arc/framework-manifest.json` | 源码、基础提示、Git 和内容指纹 |
| `OUTPUT/.arc/react-instructions.txt` | 实现基础提示 |
| `OUTPUT/.arc/verification/` | 浏览器结果、截图、trace、服务日志和私有数据库 |
| `OUTPUT_NAME.react-evidence/RUN_ID/` | 位于输出同级的测试提案、冻结套件、收集结果和完整编译报告 |

## 本地回归命令

```bash
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_react*.py'
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_acceptance_schedule.py'
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_browser_plans.py'
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_package_release.py'
```

启用实机浏览器后端检查（PowerShell）：

```powershell
$env:REACT_BROWSER_TESTS='1'
$env:REACT_PLAYWRIGHT_CLI='C:/path/to/node_modules/@playwright/test/cli.js'
$env:REACT_BROWSER_CHANNEL='msedge'
uv run --offline --no-cache python -m unittest tests.test_browser_plans
```

## 从零生成与固定外部验收

```bash
uv run python scripts/evaluate_react.py input -o outputs/fresh-trial --external-tests PATH_TO_EXTERNAL_TESTS --playwright-cli PATH_TO_PLAYWRIGHT_CLI --channel msedge --test-timeout-ms 10000
```

结果写入 `outputs/fresh-trial.evaluation.json`，外部测试仅作生成结束后的离线验证，不向模型侧暴露。

## 版本管理与送测包

### 发布版本、分支与标签

- `pyproject.toml` 的 `project.version` 为 Agent 发布版本的唯一配置来源，采用 PEP 440；`uv.lock` 随项目版本同步校验。当前发布版本为 **`0.1.0a15.post3`（Lite 15d）**。
- GitHub 远端 `upstream`（`https://github.com/Vermilion-Zhu/requirement-compilation-structure.git`）的活跃分支为 `experiment/react-lite`，主线连续里程碑标签为 `lite-v0.1.0a3` .. `lite-v0.1.0a15.post3`（历史标签 `react-v0.1.0a1`、`react-v0.1.0a2` 保留早期快照）。
- 送测 ZIP 按 `Lite 用途 YYYYMMDD dzs.zip` 命名，例如 `Lite 15d Field Separation and Shared Followup 20261214 dzs.zip`。

### 打包

在已提交且工作区干净的仓库根目录执行，输出放入忽略目录：

```bash
uv run python scripts/package.py --engine react --output "output/releases/Lite <用途> YYYYMMDD dzs.zip"
```

包内 `agent-release.json` 记录 `schema_version`、`version`、`engine`（`react`）、`source_commit`、`dirty_paths` 与各文件 `files` SHA-256 指纹。平台通过固定入口命令 `main.py INPUT --output-dir OUTPUT` 自动选择轻量引擎。

## 参考策略与研究记录

实现与演进吸收了单会话线性动作/观察循环、紧凑工具契约与独立浏览器端到端验证等工程模式。早期策略比较、原始日志与研究出处详见 [实验记录](REACT_EXPERIMENT.md)。
