# 轻量网站 Agent 阶段交接

更新于 2026-12-17。当前发布基线为 **Lite 15d (`0.1.0a15.post3`)**，对应标签 `lite-v0.1.0a15.post3`、提交 `7c44e05`（及本次文档同步提交）。

## 仓库、分支与远端说明

- **活跃分支**：`experiment/react-lite`（送测主线，当前与 `lite-14b` 工作树基线一致）。
- **远端 `upstream`**：`https://github.com/Vermilion-Zhu/requirement-compilation-structure.git`。推送显式指定 `upstream`，不使用已失效的旧 `origin`，**严禁 `--force` 强推**。
- **保留未动分支**：`main`、`bookstack`、`chore/agent-cleanup`（原十三阶段结构对照基线 `39eae6b`），以及队友分支 `experiment/lite-plan-batches`。
- **里程碑标签**：`lite-v0.1.0a3` .. `lite-v0.1.0a15.post3` 均位于 `experiment/react-lite` 历史主线上；更早原型与实验详情见 [CHANGELOG.md](CHANGELOG.md) 与 [README.md](README.md)。

## 当前验证基线与阶段目标

- **Lite 15d 平台正式版八项实测（2026-12-15）**：总通过 **`568 / 715`（`79.4%`）**，总得分 **`97.18`**，模型开销 `30.2751 CNY`，总 Token `162.226M`，总耗时 `465m 5s`。
  - 公开六项 **`472 / 515`（`91.65%`）**：`BookStack 35/35`（`100.0%`）、`Keep 33/33`（`100.0%`）、`StackOverflow 62/67`（`92.5%`）、`12306 130/142`（`91.5%`）、`Ctrip 138/152`（`90.8%`）、`PrestaShop 74/86`（`86.0%`）。
  - 竞赛盲测两项 **`96 / 200`（`48.0%`）**：`GitHub 41/100`（`41.0%`）、`Spreadsheet 55/100`（`55.0%`）。
- **离线单元测试回归（`7c44e05`）**：219 项全过（其中 32 项实机浏览器用例离线跳过）。
- **阶段目标**：单份通用发布包在正式版八项达到 **`>= 644 / 715`（`90.0%`）**；当前距目标仍差 `76` 条，需常规稳态与盲测两翼同步提升。

## 常用本地命令（PowerShell）

以下默认在清理过的 Lite 仓库根目录执行。

### 1. 离线全套框架回归

```powershell
$env:PYTHONPATH='.'
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_react*.py'
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_acceptance_schedule.py'
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_browser_plans.py'
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_package_release.py'
```

### 2. 锁文件校验

```powershell
uv lock --check --offline --no-cache
```

### 3. 实机浏览器回归

需指向本机可用 Playwright CLI 与浏览器通道（`msedge` 或 `chrome`）：

```powershell
$env:REACT_BROWSER_TESTS='1'
$env:REACT_PLAYWRIGHT_CLI='C:/path/to/node_modules/@playwright/test/cli.js'
$env:REACT_BROWSER_CHANNEL='msedge'
uv run --offline --no-cache python -m unittest discover -s tests -p 'test_browser_plans.py'
```

### 4. 送测打包

打包前核对工作树干净且 `pyproject.toml` 与 `uv.lock` 版本一致，输出保存于忽略目录 `output/releases/`：

```powershell
uv run python scripts/package.py --engine react --output "output/releases/Lite <用途> YYYYMMDD dzs.zip"
```

打包完成后，结合 `agent-release.json` 校验 `version`、`engine=react`、`source_commit`、`dirty_paths` 与文件 SHA-256 指纹。

## 下一轮待办（Lite 15e 候选清单）

以下基于 `Lite 15d` 铁路与商城原包离线复盘确认的 5 项通用框架待修点，每项实施后均须重新通过单元测试回归与实机浏览器验证：

1. **[plan_runtime.ts](infrastructure/react_agent/plan_runtime.ts)**：放宽或适配 `visibleInteger` 对复合计数与倒计时文本（如 `"Showing 1-12 of 19 item(s)"`、`MM:SS`）的处理，避免误判卡死或逼迫模型改写时间显示；修复 `describeStep` 对 `press` 操作丢弃 `value` 的问题；修复 `either_action` 分支引用未定义 `navigationRoles` 的 `ReferenceError`；补齐浮动单元格 `gridcell` 写值支持。
2. **[acceptance_schedule.py](infrastructure/react_agent/acceptance_schedule.py)**：调整 `shared_progress()` 分组与聚合同步判定，避免多条命中相同记录身份冲突的共享下游用例（如 `12306` 连续下单后查询 `G1001`）因操作路径略有不同被拆成单元素组而错过共享跟进。
3. **[submission.py](infrastructure/react_agent/submission.py)**：修复单场景模块在测试补编被拒时未能持续保留同源缺失/恢复跟踪的问题。
4. **[test_plan.py](infrastructure/react_agent/test_plan.py) / [runner.py](infrastructure/react_agent/runner.py)**：改进 `build_contract_audit()` 对部分覆盖需求的识别，避免 `unchecked_ui_declarations[:20]` 被首屏样板控件占满，并修正在 `VERIFICATION_STALLED` 边界下 `CONTRACT_AUDIT_REQUIRED` 的触发门槛与延后用例展示。
5. **[prompt.py](infrastructure/react_agent/prompt.py)**：在通用交互规范中补充表格单元格（`gridcell`）编辑失焦提交等通用约束，服务高密度交互界面与公式/透视场景。

## 研发与评测红线

- **严格零任务特判**：禁止针对 `12306`、`Ctrip`、`PrestaShop`、`GitHub`、`Spreadsheet` 等任何单一任务名称或业务词汇编写特判规则或硬编码分流。
- **外部测试隔离**：外部课程用例与归档报告仅作离线归因与对比评测，严禁向测试生成或应用实现提示词泄漏任何外部测试用例内容。
- **禁止手工修补生成应用**：验证框架改动时，必须基于原始需求从零运行或使用冻结对照回放，不得人工修改生成产物冒充模型能力。
- **发布核验**：每次对外送测均须保留包内 `agent-release.json`、源码提交号、包整包 SHA-256 及离线回归记录。
