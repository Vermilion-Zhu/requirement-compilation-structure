# Requirement Compilation Agent — 整合说明

## Lite 15d 候选 · 2026-12-14

- 共享状态下游二次跟进（承接 `5234040`）：当同序全量共享状态复验显示至少两条不同来源场景均推进至同一更晚失败步骤且额度允许时，开启一次最多 2 个模型回合的受控跟进并保留基线快照；若已过项回退、目标失败步退回/消失或共享复验不完整则自动恢复。浏览器断言失败附带最多 2 条可见 `role="alert"` 摘录（单条 ≤180 字符）。
- 构建期 Vite 字段分隔预转换插件（`initialize_react_project` + `record_fields.ts`）：仅在新脚手架创建 `frontend/vite.config.ts` 时注入插件（保持模型侧 TSX 源码、既有自定义配置不变，缺失插件时无损退化）；将同一记录中以显式分隔符（`·`、`•`、`→`、`—`、`|`）连接的独立 `{obj.field}` 包裹进 `<span>` 满足精确可见文本定位，同时严格保护紧邻/带空格货币符号与单位、范围连接符（`–`）、完整路由/短句、标题与表头及交互式 ARIA 角色。
- 负例集合不变断言与防隐藏既有记录约束：测试 DSL 新增 `remember_count` 与 `count_delta`（等待父容器可见及 120ms 计数稳定），校验被拒写入或越权删除后同范围记录数保持不变；在 `prompt.py` 与 `runner.py` 共享状态终审提示中明确禁止展示校验或权限错误时隐藏/清空既有持久化记录。
- 核验状态：217 项单元测试全过（含 32 项实机用例离线跳过）、`remember_count` 实机 Edge 验证、`controls15d.py` 与 `followup-replay.py` 通过；独立全新目录跨任务构建一致（Ctrip 两轮前端构建 `dist` SHA-256 100% 相同）且四项课程对照合计 372 → 384 / 446（携程 122 → 133/152，+12 新增、唯一超时项 `REQ-5.9: Require company taxpayer ID` 独立 3 次复检基线 1/3→2/3→1/3 vs 方案二稳定 3/3；铁路 129/142、Stack Overflow 59 → 60/66、PrestaShop 62/86 均零丢失）。2026-12-15 平台正式版 8 项实测 568/715（79.4%，得分 97.18，162.226M tokens / 30.2751 CNY；公开 472/515 = 91.65%、盲测 96/200 = 48.0%）。相对 15c（557/715），携程 121→138/152（+17）、Stack 60→62/67（+2）、铁路 129→130/142（+1），BookStack 35/35 与 Keep 33/33 保持满分，PrestaShop 79→74/86（-5）、GitHub 45→41/100（-4）、Spreadsheet 55/100 持平。原包复盘确认 PrestaShop 退步系 `visibleInteger` 对复合计数串过严触发停滞，铁路费用升高系单次 300s 超时重试与步数增加。

## Lite 15c 候选 · 2026-12-13

- 合并 15b 的验收一致性工作。按批建立场景索引，复用同一次校验结果，缩短异常批次的恢复路径。
- 统一操作角色和重置候选值的反馈，要求在同一记录中核对字段。修复决策同时报告目标失败和回归证据。
- 连续两次全量中断且已查、未查范围都足够大时，优先检查未覆盖窗口。局部通过仍需全量确认。
- 调度回放仅估算用例执行量。平台准确率和实际 Token 待测。

## Lite 15b 候选 · 2026-12-13

- 同一路由下，已声明入口之后的连续点击如果出现相互矛盾的角色猜测，浏览器检查允许的角色中只有一个匹配项。保留原文角色、区域约束和精确文本。
- 未参与差值比较的数值快照仅检查目标可见性。单步场景明确给出重置操作、字段和两个合法值时，保留原文允许的两种结果。
- 同源补编未恢复的部分场景标记为部分覆盖。测试计划增加变量绑定错误位置、整数上下界和排序逆序诊断。
- 保持 15a 实现提示、修复调度和额度。未在正式平台验证。

## Lite 15a 候选 · 2026-12-12

- 基于 14d。修复当前场景时附上可追溯的需求原文和控件归属。原文与生成的操作步骤分开，身份核对只传布尔标记。临时摘录不写回历史。
- 正向单行文本断言检查目标可见性并读取渲染文字，与多行断言一致。负向检查保持原样。
- 调整独立字段、行内分隔符和完整消息的生成示例。保留 14d 的修复预算、回滚和调度策略。
- 正式版八项 498/715。合成片段的文字可读性不能代表整站功能或版式。

## Lite 14b 候选 · 2026-12-12

- 多条测试从同一路由沿相同操作路径进入，且对同名入口猜测了相互冲突的按钮和链接角色时，检查两种角色合计只出现一个入口。保留明确声明的角色。
- 共享库终审按用例标识检查原有通过项，复验超时、结果不完整或已通过用例回归时恢复基线。
- 对共用一个来源的散文需求，保留合格用例，在普通缺失场景之后用剩余补编额度修正被拒的同源用例。记录未能恢复的标题和来源。
- 生成提示区分页面标题、可见说明、独立字段值和数值输出。平台收益待验证。

## Lite 14a 候选 · 2026-12-11

- 基于 Lite 13e（`6a9e30f`，已含 13b 首轮全抽样执行、13c 未编译场景首轮交接、13d 共享库回放与 13e 未命名导航归属校验），面向全量八项任务（六项公开常规 + 两项高测试密度盲测）完成通用架构整合，零任务特判。
- 测试计划与高密度拆分：散文无显式 `scenarios` 模块在 `partition_contracts` 中按至少 2 场景权重分批，并在计划编译提示中对无显式场景或复合规则模块生成 2–3 条独立职责用例（持久化正向、派生/公式/状态更新、校验拒绝/越权不变）；运行步数预算按 `effective_scenarios` 自适应对齐。
- 运行时与测试 DSL 整合：合入 `12c` 区域语义局部归因（裸 `div` 命名区域仅阻断所属或引用用例，无关用例记入 `arc-dom-warning` 并在终审汇总）、`12d` 整数基线差值（`remember_number` + `number_delta` 校验 `baseline±N` 与恢复）、`12f` 视口与键盘焦点（`viewport`、`in_viewport`、`focused`）；统一 `combobox` 在 `fill` 与 `select_option` 下对原生 `<select>`、可编辑 `<input role="combobox">` 与自定义非编辑触发器 + `role="option"` 的双向兼容。
- 稳态双边界终审与共享库子集回放：`replay_shared_state` 在存在至少 2 条已通过用例时按已通过子集执行单库连续回放（不再因存在少量延后用例而整体跳过）；在 `ACCEPTANCE_PASSED` 与存在实际缺口（未覆盖需求/场景、共享库失败、DOM 告警）的 `VERIFICATION_STALLED` 双稳态边界激活一次 `CONTRACT_AUDIT_REQUIRED`，配套预置免配置 Node + Playwright 探针底座 `scripts/_arc_oracle_harness.mjs` 与 `baseline_passing <= candidate_passing` 单调通过集回滚护盾。
- 修复调度与回滚反馈：合入 `13f` 守卫回滚诊断反馈（目标失败步推进但守卫回归时保留进展定位并明确指出被破坏守卫），并在保持原版 FIFO 调度与 `repair_limit = 6` 的前提下新增连续 4 次 `rolled_back` 自动延后上限（历史 30+ 归档包回放零误伤有效救援）。
- 生成侧通用规范增强：补充领域引擎（公式求值、排序筛选、透视聚合、状态机权限）真实计算要求、原生 `<select>` / `<input type="radio|checkbox">` 优先、输入框点击展开选择器兼容，以及共享库跨会话按用户隔离与重名记录更新/去重守卫。离线 192 项回归、8 项实机 Edge 浏览器回归与六套公开规格（514 场景 / 500 历史用例）核验通过，平台八项实测成绩待验证。

## Lite 13e 候选 · 2026-12-10

- 保留原文明示操作位于未命名导航的证据，并用现有 `within` 执行作用域校验。原场景明确要求点击该导航控件时，测试计划必须实际执行点击。
- 基于 13d 的 BookStack 原包和合法导航页面对照，校验冻结测试能区分导航内外。六项公开任务的 500 条历史计划中只改动一条有出处的测试。

## Lite 13d 候选 · 2026-12-09

- 逐例新库的全套冻结自测通过后，时间充足时复用同一套用例，在一个共享的新数据库里再跑一次。定位到的状态相关失败进入既有终审。
- 有实际代码变更且逐例自测再次通过时，复核共享库结果一次。共享证据独立记录，结合源场景前置条件决定修复。

## Lite 13c 候选 · 2026-12-09

- 基于 Lite 13b，在首次实现请求中按需求列出未编译的冻结验收场景。场景指向原文，同一既有实现轮已可处理相关流程。
- 用携程归档的实际 138 条冻结验收回放交接，首轮收到全部 14 条缺口，覆盖 11 项需求。

## Lite 13b 候选 · 2026-12-09

- 基于 Lite 12b，首轮抽样执行全部已选用例，避免前两个失败遮住后续分支结果。抽样规模与全局时限沿用现有配置。
- 本机 Edge 复现对照中，旧版执行 2/3，新版执行 3/3。新增分支的失败随首轮报告返回给实现 Agent。

## Lite 12b 候选 · 2026-12-05

- 基于 Lite 12a 与 11a 对照取证，剥离盲测负向机制并保留常规正向增益（无任何已知任务特判）。
- 修复调度回退至 `11a` 原版零错位 FIFO（消除 `repair_focus` 与 `first_failure`/`prepare_trial` 基线脱节及无保护裸改），`verify` 内联失败上限提升至 8 条并保留单条 >2400 字符超长报错首尾截断；`contract_audit` 仅在确实存在未覆盖需求/场景或前端硬编码种子邮箱告警时触发，保留全量通过快照恢复。
- 运行时移除全页 `<header>` 双元素扫描，散文无引号 `X is a named region` 标记 `prose_region=True` 不纳入全页 `regionOnlyLabels` 致命检查（显式 `(role=region)` 与具名金额区域照常严格校验）；未声明动作角色合并收窄至完整 `within` 祖先链完全一致的同一显式容器内。
- 修复网格 `fillGridOrControl` 顺序：优先复用单元格内可见输入框或与单元格几何重叠的已聚焦浮动编辑器（同时防止误写页面其他聚焦搜索框），避免先 `dblclick` 再 `fill` 时二次双击关闭浮层。
- 补充通用生成规范：关闭弹窗后的提交状态反馈须渲染在弹窗外、具名数值指标区域保持纯数值文本、动态列表合并渲染整句避免单独包裹用户名节点与顶栏身份撞名。

## Lite 12a 候选 · 2026-12-04

- 基于 Lite 11a，面向盲测与 Beta 变体的框架泛化改造，不含任何已知任务特判。
- 编译器去脆性：散文限定词（Each/The/A…）不再被抽成字面命名区域；跨需求无关子页面的同名导航不再强制 `within`；表格列声明兼容 grid/treegrid 与 exposes/displays 等句式；记录级 `within` 会补齐场景声明区域。
- 跨批次角色统一：原文未限定角色的同名入口在不同用例中分别写成 link/button 时，统一为 `navigation_role="either"`，运行时要求作用域内 link∪button 恰好一个，杜绝“空 `<a>` + `<button>` 并排喂两批自测”。
- 运行时：网格单元格 `fill`/`press` 适配内嵌编辑器、双击激活与重叠浮动编辑器；无目标 `press` 作用于焦点；新增同源 `check="url"`。重复操作扫描会纳入尺寸为零且仍可通过角色定位的链接，忽略隐藏及惰性元素，并拦截同一导航、页眉、表单或对话框内同名链接与按钮及仅大小写不同的重复按钮。
- 运行器：`verify` 反馈最多内联 4 条失败用例并截断超长定位器堆栈，保留请求历史前缀；构建日志截断至 8000 字符；修复调度优先共享前置（失败步 ≤ 3），同点连续 2 轮无进展让位，单例最多 6 轮。
- 首次全量自测通过且存在覆盖缺口或契约风险时，触发一次 `CONTRACT_AUDIT_REQUIRED`。终审超限或发生异常时恢复此前的已验收快照。模型或基础设施异常仍会记录其失败状态。
- 吸收 Codex 审查 7 条意见（快照按完整检查点比对、声明角色优先、对话框/记录作用域收紧、浮动编辑器需与单元格重叠、URL 校验同源、aria-labelledby 优先、恢复介词类无引号名称）。

## Lite 11a 候选 · 2026-12-04

- 基于 Lite 10g（含 10f 通用 ARIA/布局守卫及 10g 代理断流重试与容器/字段同名冲突拦截）。
- 移植 `submission.py` 独立小批漏编恢复（每批最多 4 条、限额 6 次调用 / 180 秒，常规批次优先），避免 100 场景盲测及大型任务因单批缺口超过 3 条而静默丢弃验收。
- 为网格/电子表格类任务补齐生成侧语义约定（`role="grid"`/`role="gridcell"` 坐标命名、非编辑态显示值与 `aria-selected`）及测试 DSL `dblclick` 原语；运行时 `check="value"` 在网格/单元格上自动读取可见内部编辑器值或渲染文本，不影响原生表单控件行为。
- 新增基于补丁上下文（±6 行）的跨需求影响守卫（`impact_guard`），在原有 2 个保护名额内优先纳入补丁实际触及的其他需求已通过用例，遏制后期修复拆东墙补西墙。离线 176 项与 6 项实机 Edge 回归通过。

## Lite 10g 候选 · 2026-12-04

- 基于 Lite 10f。扩展 `runner.py` 代理瞬时错误重试判定，覆盖 `model_proxy_error` + `proxy_error` 下包装的 HTTP/2 `stream error`、`PROTOCOL_ERROR`、`broken pipe`、`unexpected eof`、`connection closed`、`timeout` 等传输失败（仍不重试 `Malformed JSON` 等真实参数错误），修复 BookStack 10f 第 16 步零重试中止问题。
- 在生成侧与网站默认契约中禁止容器（`section`/`div`/`form`/`region`）与内层表单控件复用同名 `aria-label`（避免 Playwright `getByLabel` strict-mode 冲突），并禁止在 UI 中按特定种子账号/邮箱硬编码显示名覆盖。
- 扩展运行时 DOM 卫生检查（`findDomHygieneIssue`），在全显式步骤通过前同步拦截容器与内层表单控件重名冲突（保留显式双重声明豁免）。离线 171 项与 5 项实机 Edge 回归通过。

## Lite 10f 候选 · 2026-12-04

- 基于 Lite 10d。扩展需求编译提取显式命名区域、具名金额区域及导航项声明，并在计划校验中保留原文显式作用域与导航角色。
- 为生成侧与网站默认契约补充通用前端可访问性与布局守卫：命名区域必须显式使用 `role="region"` 或 `<section aria-label>`；控件嵌套在所属命名地标内；同导航区每个操作名最多渲染一个交互控件；可点击标签使用 `<button>`/`<a>`，下拉框默认原生 `<select>`；弹窗限高可滚保证操作按钮在视口内可点。
- 运行时对同导航区 `link`/`button` 强制联合唯一性检查，并在所有显式步骤通过前补充零误报的裸 `div`/`span`/`p` 区域语义检查（交互后重扫）。离线 168 项与 4 项实机 Edge 回归及商城 10d/10e 真机对照通过，平台八项成绩待验证。

## Lite 10d 候选 · 2026-12-02

- 基于 Lite 10b。回归检查优先选择已通过且拥有当前失败控件的场景，每次修复仍最多复验两条。
- 编译器在冻结测试计划前拦截 Playwright 不支持的角色，报告出错的步骤和定位项。
- 铁路乘客回放验证了回归用例选择。PrestaShop 历史计划复现了无效角色拦截。平台成绩待验证。

## Lite 10b 候选 · 2026-11-30

- 测试计划可引用同批场景共用的入口。编译器将其展开为到达条件检查、点击和再次确认，各用例在独立会话中执行。
- 具名记录继承声明中的集合归属。记录可用于作用域和断言，也可按独立可见文本识别。测试编译错误提供字段和步骤位置。
- 恢复旧验收基线时仅向模型重发当前用例与回滚证据，完整验收照常归档。

## Lite 10a 候选 · 2026-11-29

- 测试计划可在动作作用域中按原文声明的记录名称或表格列值定位记录。运行器先验证记录唯一，再操作其中的控件。原文允许的多个角色按同一条记录校验。
- 本地回放通过铁路乘客选择与支付、携程指定旅客删除和 PrestaShop 指定愿望单删除。六项从零生成的官方结果待验证，使用 09g 作为对照。

## Lite 09g · 2026-11-29

- 从公开需求提取明确采用链接的命名结果集合。实现 Agent 在首次编写集合时复用该角色，每条记录保留一个打开详情的入口。
- 测试编译与实现共用这条声明。点击前校验集合内同名链接和按钮合计恰好一个，并按原文角色执行。原文明示的其他按钮继续保留。
- 本地在未修改的 Stack 09d 与 09f 生成应用上执行同一断言。09d 通过，09f 因匹配两个入口失败。真实模型生成与平台结果待验证。

## Lite 09f · 2026-11-29

- 可选补编请求超时或传输失败时，记录仍未覆盖的场景并继续编译后续常规批次。补编次数和超时仍沿用 09e。

## Lite 09e · 2026-11-29

- 将可选控件上的 `checked` 布尔属性断言转为实际选中态检查，支持原生控件与 ARIA 控件。
- 相对顺序可以在命名导航内检查，数字排序的集合约束沿用原规则。
- 常规两次编译后若剩一至三个场景，整次运行最多为这批场景增加一次限时 75 秒的补编。已验收的计划继续保留，补编失败仍报告缺项。
- 测试生成和实现说明要求在有可区分的数据时验证不同筛选模式对应的结果。

## Lite 09d · 2026-11-28

- 将状态输出的 `value` 断言编译为文本断言，保留原预期数字。表单字段继续读取实际表单值。
- 在同一结果容器内核对提交后的完整多行正文。浏览器读取可见文本，检查原顺序和换行。
- 回退记录优先反馈当前目标用例在候选补丁上的失败步骤和页面跳转。恢复后原应用的失败仍单独保留，单例和全局轮数沿用 09c。

## Lite 09c · 2026-11-28

- 编译器从原文保留 `操作 within/inside 容器` 和带 `with its` 的容器子控件列表。选择器可保留明示的外层作用域，引用其他需求的操作时可指定当前场景的记录。
- 当原文声明导航切换后指定内容区随之更新，冻结计划在该视图的结果断言后检查原区域仍可见，并记录需求出处。
- 沿用 09b 的修复回退与预算。六项公开需求共 514 条场景，场景 ID 与 09b 一致。

## Lite 09b · 2026-11-28

- 对有同一应用版本及冻结失败步骤证据的修复批次，保存应用源码和构建产物。控制器复跑目标和最多两条相关已通过用例。
- 目标通过且相关用例继续通过才记为接受。通过原失败步骤后在更晚步骤失败，且相关用例继续通过，记为部分进展。其他结果恢复修改前的应用文件。
- 验收次数和修复预算继续累计，最终通过仍由冻结全量决定。修复报告保留判断结果与文件前后指纹。

## Lite 09a · 2026-11-28

- 按冻结用例累计控制器分配的模型修复轮次和失败验收次数。每例最多 6 轮，切换失败步骤、实现更新及短暂通过均保留历史计数。
- 用完预算后转去处理其他用例。最终全量继续执行后续用例，完整记录失败与未验证结果。
- 每轮修复记录用例身份和轮次。运行报告保留各用例修复、失败计数与最近失败步骤，同一冻结套件恢复运行时继续计数。
- 失败反馈记录最近主页面路由跳转，区分目标控件缺失与页面被重定向。

## Lite 09 · 2026-11-28

- 有可定位的冻结失败时，两轮诊断没有修改应用实现就优先复跑原用例。沿用暂缓调度和最终全量验收。缺少步骤证据时沿用五轮触发。
- 冻结用例反馈带上当前测试用户最近完成的操作、最近一次刷新前后的路由，以及失败断言已有的预期和实际结果。实现提示改为优先复跑冻结用例，必要时才写临时探针。

## Lite 08g · 2026-11-28

- 编译浏览器断言时，从场景原文恢复明确的父容器归属，保留来源指针。适用于现有计划中对已命名容器做内容排除的断言。
- 运行排除断言前，确认目标容器恰好存在一个实例，区分容器缺失与内容真正不存在。

## Lite 08f · 2026-11-28

- 从原文的导航项列表提取父容器。多个合法容器的同名控件要求按原文选择作用域。
- 编译时合并完全一致的重复父容器声明，并保留冲突拒绝。

## Lite 08e · 2026-11-27

- 模型代理将 TCP 连接重置包装成 HTTP 400 时，按既有预算重试同一请求。
- 多用户自测使用独立浏览器会话并共享场景数据，切换用户保留各自登录态。
- 冻结自测将 `image` 编译为固定 Playwright 识别的 `img`，保留精确名称和作用域。
- 冻结断言失败后，连续五轮无应用实现变更会自动回到验收调度。

## Lite 08d · 2026-11-26

- 允许在声明的集合容器内进一步定位单条记录。定位链仍须包含原容器，错误范围继续拒绝。
- 包含 08c 的定向复验与完整验收调度，用于六项常规任务统一回归。

## Lite 08c · 2026-11-26

- 按冻结用例及步骤追踪连续失败。同一步失败三次后暂缓该用例，给其他场景执行机会。
- 控制器自动推进通过的定向验收，并在最终验收中纳入全部冻结用例。完整通过还要求场景覆盖齐全。
- 日志按测试编译与实现统计总 token，并记录定向验收用例数。122 项离线回归和 2 项 Chrome 检查通过，官方结果待送测。

## Lite 08b · 2026-11-25

- 构建输入和产物都未变时，下一次验收可复用成功的标准构建。
- 支持在修改批次末尾运行 `verify`。前序动作失败时跳过该次验收。
- 76 项本地回归通过。真实 Chrome 正反例均验证了构建复用。

## Lite 08a · 2026-11-24

- 默认实现轮次硬上限改为初始轮次的 1.5 倍并向上取整。显式 `REACT_MAX_STEPS` 优先。
- 本次通过 71 项本地回归，平台结果待送测。

## Lite 08 · 2026-11-24

- 按公开需求的场景指针核对测试覆盖，只补编缺失场景。保留通过校验的用例并如实标记部分验收。
- 根据明确的需求证据保留控件归属与等价角色，校验独立记录的相对顺序和实际数值排序。
- Keep Lite 使用 DeepSeek 从公开需求新鲜生成，冻结自测最终 11/11 通过。后续平台成绩单独记录。

一份面向提交与评审的简要说明：这个 agent 是什么、做过哪些改动、如何运行与上传、当前验证到哪一步。
详细分析见 `docs/`（该目录不纳入版本库）：

- `docs/arc-bench-upload-gaps-and-improvements.md` — 三个版本（官方 Blank / 已跑通版 / 当前实现）的对比、
  上传阻塞点逐条分析、以及依据 `principle.md` 的改进方向
- `docs/arc-bench-step1-changes.md` — 第一轮（上线阻塞项）的完整改动日志
- `docs/arc-bench-step2-changes.md` — 第二轮（稳健性与可观测性）的完整改动日志

---

## 1. 这是什么

一个把**需求文档编译成可运行 Web 应用**的 agent。它不直接"让模型写一个网站"，而是按固定 pass 顺序
把需求编译成带契约的中间表示，再用真实测试驱动局部实现：

```
需求树 → DB Schema → 数据读写义务(Ω) → 后端 API 契约(I/O/R/W/P/Q)
      → SQL 与启动数据 → 后端 HTTP 测试与实现 → UI/数据设计 → UI 存在性测试与实现
      → Trigger 设计 → 端到端测试、独立验收与修复
```

13 个 pass 的产物全部落在 `<应用输出目录>/.arc/`，每步都有结构化 JSON、编译日志和 Git checkpoint，
失败不会中断后续 pass，报告写在 `.arc/compilation.json`。

技术栈：Python（agent）+ 生成的 TypeScript 应用（React + Vite + Express + SQLite，
根 npm workspaces + `deploy.sh`）。

---

## 2. 已完成的改动

### 2.1 第一轮：ARC-Bench 上线阻塞项

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **M2a** | `compiler.py` 靠 `import_module("00_project_initialization")` 找 pass，入口只存在于根目录教学脚本，ZIP 少带一个就全线崩 | 13 个 pass 下沉到 `infrastructure/stages/passes/`，`compiler.py` 通过 `PASS_MODULES` 注册表解析；根脚本瘦身为 360 行纯 CLI，报告键名与 `Stage NN` 标签保持不变 |
| **M3a** | 平台会预注入任务基线（`backend/`、`frontend/` 包名不同），原实现"只创建不覆盖"导致两套脚手架混装，`npm run build` 必挂 | 00 阶段先分类 `empty / scaffold / foreign`；foreign 时把冲突项**移动**（不删除）到 `.arc/baseline_backup/<时间戳>/`，写 `.arc/baseline_handling.json`；`ARC_KEEP_BASELINE=1` 可跳过接管 |
| **M4** | `deploy.sh` 契约要求遵守 HOST/PORT，原实现只用 PORT；且每次启动都重装依赖 | `server.ts` 绑定 `HOST ?? "0.0.0.0"`；`deploy.sh` 回显并导出 HOST/PORT，检测到已安装的 workspace 时跳过 `npm install` |
| **M5** | 任何异常都 `SystemExit(0)`，平台无法区分"部分完成"和"什么都没产出" | 有 `deploy.sh` + `package.json` → 0；无产物 → 1；Ctrl-C → 130；用法错误 → 2 |
| **M6** | 不认 `--type`（平台一旦传就 argparse 报错退出），完全不读 `ARCBENCH_*` | 接受 `--type` / `ARCBENCH_TASK_TYPE`，位置参数与输出目录可用 `ARCBENCH_TASK_DIR` / `ARCBENCH_OUTPUT_DIR` 兜底；非 web 任务提前失败并说明原因 |
| **M7** | 恒发 `max_completion_tokens=320000`，且强制 `response_format=json_object`，任一被端点拒绝就 13 个 pass 全 FAILED；`MODEL` 也可能未被注入 | 默认不发送输出上限（仅显式设置时发送）；`response_format` 被拒时降级为 prompt-only 并**重建提示词**重试；宽容解析 Markdown 围栏；模型名回退 `deepseek-flash`；平台运行时不再读本地 `.env` |
| **M7b** | `dict \| None` 注解在 import 期求值，Python < 3.10 会 `TypeError` | 相关模块统一补 `from __future__ import annotations` |

### 2.2 第二轮：稳健性与可观测性

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **M9 输入容错** | 只读 `requirements.yaml`；任何一张引用图缺失都会在**写出需求快照之前**抛错，导致 02–12 全部连锁失败；场景/步骤缺 `id` 会 `KeyError` | 新增 `stages/requirements/input_materials.py`：先落盘 `requirements.json`，再收集 `requirements.md` / `prerequisites.md` / `assets/` / `reference/` 到 `.arc/input_materials.json`；缺失、越界或格式错误的图片与材料只记 `.arc/input_warnings.json` 并在日志中以 `[INPUT WARNING]` 提示；`RequirementTree` 对缺失/重复 id、非字符串 `description`、非列表 `children` 做确定性归一化 |
| **S3 文案** | 运行期报错仍提示 "Run 00_project_initialization.py first"，线上看不到这个文件 | 全部改为 pass 名称，例如 "Run the project-initialization pass (00) first" |
| **S1 可视化为空** | 网站上没有逐需求状态、追溯视图与提交历史 | 内置 `arcbench-agent-runtime`（ZIP 根目录 + `requirements.txt` 的 `./arcbench-agent-runtime`），新增 `shared/project/runtime_events.py` 适配层：记录 run 状态、需求树、`DESIGNED / IMPLEMENTED / PASSED` 状态与提交历史刷新信号；SDK 缺失或目录不可写时**静默降级**，绝不影响编译 |
| **契约可视化** | `interfaces` / `tests` 两张表一直是空的，网站只能看到需求级状态 | 06 写入 API 契约（含需求归属），09 写入页面契约，11 写入 trigger 契约并回填 API 的 `callers`；08 / 10 / 12 写入后端、UI、E2E、独立验收四类测试行（含文件路径与通过状态），API 实现完成后回填 `implemented` 与实现文件 |
| **测试基线** | 仓库原有 47 条用例针对已被替换的契约（整文件替换、编译器托管 wiring、扁平 tool call），长期红着，掩盖真实回归 | 修好可由当前 API 表达的（导入、签名、tool 形状、`schemas()` 结构、httpx 超时断言）；其余以 `ARC_LEGACY_TESTS=1` 门控跳过并注明原因 |

### 2.3 第三轮：冒烟日志驱动的四项修正

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **读取权限** | 日志里有 10 次 `This task cannot read this file`，全部发生在第 12 阶段的独立验收生成/复核，白耗了修复轮次 | 验收任务的只读白名单补上编译器自有基础设施与元数据（三个 `package.json`、`db/initialize.ts`、`db/client.ts`、`playwright.e2e.config.ts`、`vite.e2e.config.ts`）；错误信息改为列出"本次可读文件"并明确"应用源码不可读，请改用任务证据"；验收提示词同步说明，避免反复重试 |
| **轮次预算** | 冒烟中 REQ-2 的独立验收用到 9/10 轮，接近耗尽 | 所有 agent 循环的 `max_turns` 默认值 10 → **20**（05 数据库修复、08 后端 TDD、10 UI TDD、12 触发器/验收），CLI 默认值同步；按"优先保证正确率"的要求，接受最坏情况下更长 |
| **E2E 启动开销** | 每次 E2E 都重新拉起 Vite + 后端 | 每个应用只起一对服务器并跨多次 E2E 复用：端口固定、后端源码指纹变化时才重启、数据库复用并由 fixture 每测例清空；Playwright 用 `reuseExistingServer` 跳过启动；失败自动回退并在本阶段停用复用，阶段结束 `stop_e2e_servers` 回收（并用 bookstack 真实产物本地复现后修好四处：Vite 相对路径、.arc 未建即写日志、重启后端复用已删除的临时目录、runner 后端未回收；runner 现在**完全静默**，执行模式只写 .arc/e2e-runs.jsonl，Playwright 报告解析另有前缀容错） |
| **日志分析工具** | 上一轮的分析是一次性脚本 | 新增 `scripts/analyze_log.py`：解析阶段耗时、检查命令分类与最慢项、模型调用/令牌/分阶段耗时、编辑轮次与拒绝、读取拒绝与被请求文件、依赖安装、Git checkpoint、最终状态；支持 `--json` 与 `--top`，并有单元测试 |

### 2.12 实验：Lite 实现规划与分批验收

| 项 | 内容 |
| --- | --- |
| 功能 | Lite 支持可选的规划和分批实现。每批运行归属用例及最多两条直接依赖的前序回归，末批通过后跑全量套件 |
| 开关 | `--plan-batches`、`REACT_PLAN_BATCHES=1`，或 `scripts/package.py --engine react --plan-batches` 写入发布清单。分批默认关闭 |
| 交接 | 复用规划请求，从显式需求引用识别跨批 obligation。校验提供和消费需求、原文指针及冻结用例归属。回退分组保留可解析的原文引用 |
| 证据 | `implementation-plan.json` 保存义务定义。`react-report.json` 保存实际用例结果、应用指纹、批次用量和回归检查，`react-submission.json` 保存规划耗时和用量 |
| 边界 | 规划接收需求和冻结用例清单。用例未运行或无法匹配具体提供方场景时，义务没有通过证据。前序回归失败会阻止当前批被记为通过 |
| 缓存 | 切批只追加批次、未发契约和传入义务，保留完整会话前缀。按批记录 `first_request_usage` |
| 验收 | 浏览器计划在冻结前校正明确的实体变量和反馈控件归属错配，支持布尔 `checked` 断言、`has` 后代过滤和文本一致性校验。第 05 轮按场景数分配 2 至 8 次只读复核额度 |
| 调度 | 第 05 轮增加 `defer_batch`、依赖阻塞与有限恢复。同一源码和用例集合复用最近失败证据，限制连续空动作及无进展扩轮。最终验收收集完整结果，保留 `PARTIAL` 状态 |
| 数据 | 新增 `batch_events`、`scheduling`、`final_cases` 和冻结前冲突记录。可用 `scripts/summarize_batch_runs.py` 汇总平台和内部指标 |
| 构建 | 分批模式优先 `verify`，按源码和产物指纹复用成功构建。约定命名的临时检查脚本不使前序证据失效 |
| 绑定 | 支持按原始场景 ID 或指针唯一匹配冻结用例。保留未绑定原因和分布，不为歧义分支推测用例 |

### 2.11 第十一轮：提交前语义探针（M10）

| 项 | 内容 |
| --- | --- |
| 功能 | `scripts/preflight.py --app <构建产物>`：从 `.arc` 的 requirements + ui_design 抽出静态路由页根、命名地标、Follow-in-navigation 角色和 `"X"(role=Y)` 契约，启动应用（或 `--base-url` 复用）并用应用自带 Playwright 在真实浏览器中检查；failures 阻断提交，warnings 需 `--strict` 才阻断 |
| 设计 | 检查分三层：静态路由页根可见（重定向视为 auth-gated 跳过）、入口 `/` 的区域内容 + 命名地标 + 导航项角色、其它需求控件作为 advisory warning |
| 验证 | 对 `breadcrumb_fixed_stackoverflow` 构建产物报出 3 个失败（入口无区域、Main navigation 缺失、Questions 是 link）；全量 316 tests |
| 文件 | `infrastructure/shared/project/preflight.py`、`preflight_probe.mjs`、`scripts/preflight.py`（`.gitignore` 放行）、`tests/test_preflight.py` |

### 2.10 第十轮：入口路由与命名地标/导航角色（M8、M9）

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **入口路由** | stackoverflow 外部 9/27：/ 只有占位 Home，没有 Question feed；内部测试只覆盖设计页面 | 设计/实现提示词要求入口路由是真实页面；semantic_issues 在需求提到 homepage 而设计无 route / 时报告 |
| **命名地标与导航角色** | 需求写 "Main navigation"/"Follow Questions"，设计与实现却是 "Primary navigation" + link，外部 helper 按 button 定位全部 10s 超时 | 抽取需求 "X"(role=Y)、定点 navigation、Follow X in Navigation 校验；导航项角色规则改为"需求称 link 才用 link，否则 button"；修复回合接收这些契约；status/alert 与 link/button 的 type 自动纠正 |
| **验证** | — | 在 readcrumb_fixed_stackoverflow 产物上报出导航名、Questions 角色、缺首页；在 keep 产物上报出 alert/status 冲突；全量 308 tests |



| 项 | 内容 |
| --- | --- |
| 重放点 | `pre-m4` 检查点（`b92f2a1`，bookstack 12/12）之上，保留 `8b4b5a0` 的导航守卫 |
| 合并 | M4 的 `state`/`status`/动态 name 与守卫的"仅壳声明主导航"共存：design/implementation 提示词合并为同一段，`semantic_issues` 同时保留状态校验与重复导航检查 |
| 测试 | `test_ui_semantics.py` 合并为 30 条（守卫 5 条 + M4 7 条 + 原有）；全量 289 tests |

### 2.8 第八轮：导航地标守卫（bookstack 回归修复）

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **第二个 navigation 地标** | bookstack 外部从 11/12 跌到 3/11：该轮设计把面包屑建模成 3 个页面级 `navigation`，每个都含 "Books" 链接；外部 `go()` 的 `getByRole('navigation').filter(has link 'Books').getByRole('link', {name:'Books'})` 解析到 2 个元素，9 条用例 strict-mode 失败 | 设计提示词明确"面包屑/分段切换器是页面内容（链接容器），只有应用壳声明主导航地标，除非需求显式要求面包屑导航地标"；实现提示词加同样例外；`semantic_issues` 新增"页面级 navigation 重复了壳导航链接名"的报告（用失败产物验证：恰好命中 3 个面包屑） |
| **回处理** | — | 回退 M1/M2/M4（`f87c13b`）→ 修复守卫（`8b4b5a0`）→ 重放 M1/M2（`661059c`）；M4 待守卫验证后重放 |

### 2.7 第七轮：M1 依赖可复现与 M2 等待预算

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **依赖漂移** | 模板 `tailwindcss: "^4.0.0"` 在平台镜像解析到 4.3.5，而 `@tailwindcss/oxide@4.3.5` 不存在：6 次 ETARGET、5 次安装失败、阶段 05 762 s、12 轮编辑 | 模板锁定到已验证的 `4.3.4`（含 `@tailwindcss/vite`）；`install_dependencies` 失败信息附 npm 输出尾部；新增 `ensure_database_dependencies`：同一 manifest 失败只报一次，不再重跑 npm；manifest 变化才重试 |
| **E2E 失败成本** | 失败 spec 63–64 s（2 条用例 × 30 s 测试超时） | 功能 E2E 与独立验收的生成提示词要求 `waitForResponse`/路由/关键断言使用 5–8 s 显式超时，缺失请求快速失败，30 s 仅作兜底 |

### 2.6 第六轮：全局壳（Application Shell）

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **壳被当成某一页的内容** | 产物把 `UI-header` 挂在 `UI-home` 下，导致导航只出现在部分页面；外部 `go('Books')` 要求每页都有 `navigation` 地与 `Books` 链接，9/12 用例在第一步超时。根因是设计逐需求进行、缺少应用级视图 | 元素新增 `scope`（`global`/`page`）：壳元素 `parent=null`、跨需求复用、子元素继承 global、页面不得复制主导航；设计提示词新增 `APPLICATION SHELL` 段，请求始终附带当前壳；`page_context` 把壳放在独立的 `shell` 键（页面子树不再包含壳）；实现提示词要求 `task.page.shell` 在应用入口渲染一次并包裹所有路由；`semantic_issues` 报告"global 元素嵌进页面""多页面无壳" |

### 2.5 第五轮：给 UI 设计 IR 增加可访问性语义

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **语义缺口** | IR 只有 `type`，没有 role/name；实现按"看起来像什么"选标签，于是"会跳转的编辑动作"被写成 `<a>`。外部测试按 `getByRole(button, {name:'Edit'})` 定位，整条流程失败；内部测试只用 `data-testid`，完全发现不了 | 设计提示词新增通用 `ACCESSIBILITY CONTRACT`：按**行为**而不是去向判定角色——改变数据/当前记录、提交、保存、取消、确认、删除、新增、打开编辑器或对话框 → `role: button`（即使同时改路由）；只在阅读流里切换视图（导航、面包屑、记录列表条目）→ `role: link`，其容器 → `role: navigation`；记录集合 → 带名字的 `region`；表单输入按可见标签命名。元素新增 `role`（必填）与 `name`（仅当可访问名≠可见文字）。规范化从 `type`/`input_type` 派生缺失角色，显式 role 为 button/link 时纠正同轴的 type；`semantic_issues()` 报告冲突与缺名，设计结束打印 role 分布 |
| **泛用性** | 规则不能写死某个任务 | 规则段不含任何业务词汇（测试断言规则段内不出现 book/shelf/stack 等词），只描述控件行为与可访问性语义 |

### 2.4 第四轮：D1 — Obligation 账本

| 项 | 问题 | 改动 |
| --- | --- | --- |
| **义务散落** | 字段级 R/W 在 `db_obligations`、API 设计、trigger 设计、三份验收报告里各存一半，无法回答"这条数据义务履行了吗"，`Resolved(Ω)` 只能人肉推断 | 新增 `infrastructure/shared/obligations.py`：把 6 份 artifact 投影成 `.arc/obligations.json`，每条记录带稳定的 `OBL-xxxxxxxx` ID、需求/步骤归属、`api`/`trigger` 分配者、`Inferred → Allocated → Verified → Implemented` 状态与测试证据；`Compiler._run` 每次 pass 后重建，摘要写入 `compilation.json` 并打印在收尾面板 |
| **不改门禁** | — | 纯投影：不改变任何 pass 的通过/失败、提示词或 IR；刷新失败只打印 `[OBLIGATIONS] ledger refresh skipped`，不影响编译 |

测试现状：`316 tests, OK (skipped=49)`。其中 46 条为 legacy 门控，2 条为环境门控
（真实数据库运行时 / Chromium）。`ARC_LEGACY_TESTS=1` 可重新运行 legacy 用例，便于后续移植。

**算法本身没有改动**：pass 顺序、提示词、IR 结构、验证策略与前两版一致。这两轮只保证
"能上传、能启动、输入更脏也不崩、网站上看得见进度"。

---

## 3. 与平台契约的对齐点

| 契约 | 本实现 |
| --- | --- |
| 入口 | `python3 main.py <需求目录> --output-dir <应用根>`；`main.py` 与 `requirements.txt` 在 ZIP 根 |
| 输入 | 读 `<需求目录>/requirements.yaml` 及可选材料，不写死 `input/`；材料缺失不致命 |
| 输出 | 应用直接写进 `--output-dir`，不再套一层；产物与 `.arc/` 同处应用根 |
| 启动 | 保留 `package.json` + `deploy.sh` + `frontend/` + `backend/` 结构；平台执行 `bash deploy.sh` |
| 端口 | 遵守注入的 `PORT`；未注入时默认 3000，监听 `0.0.0.0` |
| 模型 | 只读 `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `MODEL`；不写死地址或 Key；平台环境下不覆盖注入值 |
| 依赖 | agent 依赖在根 `requirements.txt`（含本地 SDK `./arcbench-agent-runtime`），应用依赖在应用自己的 `package.json` |
| 可视化 | `ARCBENCH_RUNNER_EVENTS_PATH` 的 JSONL 与 `ARCBENCH_TRACEABILITY_DIR` 的 7 张表由 `runtime_events` 写入 |
| 义务账本 | `.arc/obligations.json` 汇总每条数据义务的归属、分配者、生命周期状态与验收证据，摘要写入 `compilation.json` |
| 语义契约 | `ui_design.json` 的每个元素声明 `role`（必填）与 `name`（可访问名不同于可见文字时才声明）；实现阶段按 role 渲染，设计结束时打印 role 分布与冲突告警 |
| 应用壳 | 元素声明 `scope`（`global` = 跨页共享的 header/导航/footer，`page` = 页面内容）；壳只设计一次、跨需求复用，页面子树不含壳，实现阶段在应用入口渲染一次并包裹所有路由 |

---

## 4. 本地运行与上传

```powershell
# 环境（Node.js 22.12+ / npm / uv）
uv sync
if (-not (Test-Path .env)) { Copy-Item .env.example .env }   # 填 OPENAI_*、MODEL、MAX_OUTPUT_TOKENS(可留空)
uv run playwright install chromium

# 编译
uv run main.py ./input --output-dir ./output/demo

# 启动生成的应用
cd output/demo; bash deploy.sh
```

也可以逐个 pass 跑（教学入口仍然可用）：`uv run 00_project_initialization.py --input input --output output/demo`，
`uv run 01_explore_requirement.py ...` 依此类推。

打包上传：

```powershell
uv run python scripts\package.py -o compiler.zip
```

脚本按 Git ignore 规则裁剪，`.venv/`、`output/`、`docs/`、真实 `.env`、`*.zip` 都不会进包。
`arcbench-agent-runtime/` 必须随包（`requirements.txt` 以相对路径引用它）。

---

## 5. 验证状态

**已验证**

- 打包脚本产出结构正确的 ZIP（`main.py`、`requirements.txt`、`infrastructure/stages/passes/`、
  `arcbench-agent-runtime/`、模板与 `deploy.sh` 齐全；无 `.env`/`.venv`/`output/`）。
- 全部单元测试：`230 tests, OK (skipped=48)`，与改动前基线逐条对比 **0 回归**。
- 模拟平台调用：用官方模板冒充注入基线执行 00 阶段，基线被完整移入备份目录，
  生成的 `backend/package.json` 为 `@arc/backend`，`deploy.sh` 通过 `bash -n`。
- 本地无平台环境时：`ROOT`/`REQ` 树写入 7 张 traceability 表，`interfaces` / `tests` 表记录
  API/页面/trigger 契约与各类测试；`runner-events.jsonl` 记录 `runner_state` / `requirement_state`，
  缺失图片只产生 warning。
- **E2E 复用已用真实产物本地复现验证**：冷启动 4.27 s → 复用 3.05 s（同一条 spec、同为 2 passed），强制回退 5.03 s，三次输出均可解析且无任何 [e2e] 行。
- **全局壳已落地**：旧产物在新规则下会报"several pages share no global shell"，说明壳缺口可被设计阶段识别；
  `tests/test_ui_shell.py` 18 条覆盖 scope 继承、壳投影、页面/壳分离与提示词通用性。
- **导航守卫验证通过**：bookstack 外部在守卫 + M1/M2 后达到 **12/12**（keep 待复跑），
  `semantic_issues` 能点名失败产物里的 3 个面包屑 navigation 地标。
- **M1/M2 已落地**：模板依赖全部精确版本；安装失败带 npm 尾部且同一 manifest 不重试；
  E2E 生成提示词加入 5–8 s 等待预算（`tests/test_dependencies.py`、`tests/test_wait_budget.py`）。
- **语义 IR 已落地**：旧产物规范化后得到 button=12/link=9/navigation=0 的分布，印证"规范化只是兜底，
  语义要靠新提示词重新设计"；`tests/test_ui_semantics.py` 18 条覆盖派生、纠正、告警与提示词规则。
- **义务账本在真实产物上自洽**：用仓库内 `output/demo/.arc` 实跑得到 59 条义务 / 3 个需求，
  全部 `Implemented`、`resolved=true`（该目录缺少 trigger 产物，因此只有 `api` 分配者）。
- **两次正式任务运行已对比**（同一任务，11 需求 / 8 API / 9 页面）：第一版 4795 s、外部测试 3/12；
  含 E2E 复用的版本 10782 s、外部测试 4/12。增量中约 4.7 ks 来自"复用从未成功、每次空等 180 s"的
  路径 bug（已修复并补回归测试），约 1.0 ks 来自服务端单次延迟翻倍（调用数反而更少）；
  读取拒绝 27→0、拒绝轮次 43→21、内部冒烟从部分失败转为全绿。
- **Smoke Competition 已完成一次端到端运行**（第一轮提交的代码），13/13 pass 完成、
  23/23 后端测试通过、UI 与端到端全绿；日志显示 98 次模型调用、输入 1.32M tokens
  （其中 63% 命中缓存）、输出 186k tokens，总耗时约 34.5 分钟。第 12 阶段占 47% 时间，
  其中大半是 E2E 反复起服务；依赖安装只额外发生 3 次、每次 8 秒（首次 42 秒），
  Chromium 只真正安装一次——**证实跳过 M8 是合理的**。

**已知限制**

- 46 条 legacy 用例尚未移植到当前契约（默认跳过，`ARC_LEGACY_TESTS=1` 可运行）。
- 契约与测试明细只覆盖到"一次运行"：重跑同一任务会覆盖行而不保留历史（历史由 Git 提交承担）。
- 依赖安装仍在 05/08/10/12 触发多次、Chromium 最多装 2 次：冒烟日志显示它们是增量（8 秒），
  保持现状；真正的大头（E2E 重复起服务）已改为复用。
- 复用服务器依赖"后端源码指纹 + 健康检查"判断；若平台容器禁止长驻进程，运行时会自动回退到旧行为。
- 只支持 web 任务；`cli` / `android` 会明确失败而不是给出错误结果。

---

## 6. 下一步

完整路线图、两次运行的日志分析、助教 14 个扩展点清单与三人分工见 **`ROADMAP.md`**。近期顺序：

1. **批次 1（M1+M2）**：锁定模板依赖版本并让安装失败一次即停、可诊断；E2E 等待预算降到 5–8 s。
2. **批次 2（M3+M4）**：后端路由 / 前端接线的静态完整性检查；IR 补齐 `status`/`aria-*` 状态与动态 name，
   语义告警进入一次修复回合。
3. **批次 3（M5+M6）**：种子幂等与测试知识注入；页面/路由骨架先行。
4. **批次 4（M7）**：RAG 始终携带应用壳与全部页面，"壳先行"设计。
5. **研究轨道**：D2 实际访问校验、D3 Reference 传播、D7 `correctness.json`，以及助教扩展点实验
   （01C 视觉、02C/06A 检索、03A/03C 义务推断、05A/05C SQL 下沉、06B API→DB 分解）。

> 历史：D1 义务账本（`533e04e`）、语义 IR（`4672e4d`）、全局壳（`66a5900`）、E2E 复用与静默
> （`9e0d778`→`4e91345`）已完成；内部测试的 role/name 断言暂缓到 M4 之后。
