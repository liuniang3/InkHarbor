# DeepSeek Harness 会话界面适配清单

上游基线：[DeepSeek Harness Web UI `841f76d3`](https://github.com/deepseek-ai/deepseek-harness/tree/841f76d3c51966375ebed9b25512ebce4ac02079)，MIT。`ui/dsh/` 中的 `*.module.css` 和主题令牌来自该版本；`SessionRows.jsx`、`SessionMenu.jsx`、`Conversation.jsx` 是上游对应组件的 React 适配。项目数据库、界面导航及更新仍由CC Frontstage维护，**没有运行或分发 dsh 后端**。CC Frontstage品牌和中文用词不照抄上游。

| 上游会话界面来源 | CC Frontstage可用功能 | 自动验收 |
| --- | --- | --- |
| `ui-sidebar`、`ui-workspace/rows`；`sidebar-browser`、`workspace-management` | 可展开、缩放、收为窄栏；项目工作区树、按项目分组、单一列表；置顶项目/会话、手动拖动排序或按最近更新、正文/标题/项目搜索、行悬浮信息 | `test_sidebar.py`、`test_dsh_browser.py`、`test_dsh_sessions.py` |
| `ui-workspace/session-actions`；`context-menus`、`session-reading`、`session-unarchive`、`session-archive-active` | 会话菜单和右键；重命名、标记已读/未读、会话 ID、进入项目目录、归档筛选、归档只读查看、停止并归档、恢复；项目重命名、打开所在文件夹、移除登记但保留原目录与历史 | `test_dsh_browser.py`、`test_dsh_sessions.py`、`test_native_picker.py` |
| `ui-workspace` 的 fork 动作与 `ui-chat` 回合尾部 | 会话菜单从最近已完成回合分叉，也可从对话或轨迹选择此前已完成回合；首次主动发送才调用 `--resume` / `--fork-session` / `--session-id` / `--resume-session-at`，独立继续分支。原生编号与路由不复用到别的供应商 | `test_dsh_sessions.py` 实走正式 CLI 与隔离 loopback 服务，验证旧回合不含来源后续消息、分支能独立续聊、分叉与重启持久性 |
| `ui-conversation/skeleton`、`ui-chat/TurnNavigator`、`ui-trajectory` | 对话/轨迹标签、回合预览和跳转、回到最新、状态/时间、复制/导出、展开/折叠轨迹、轨迹正文搜索和状态筛选、从轨迹回到原消息；Markdown 保留，外部图片不自动加载 | `test_dsh_browser.py`、`test_browser.py`、`test_reference_browser.py` |
| `ui-session-panel` 与会话局部统计 | 右侧/全屏详情；消息轮数、原生 CLI 提供的输入输出/耗时、归档状态、项目、附件名、回到发送附件的消息。轨迹显示原生可见工具名、模型和缓存统计。不推测历史缺失数据 | `test_dsh_browser.py`、`test_dsh_sessions.py`、`test_projects.py` |
| CC Frontstage独有兼容项 | `ccfrontstage://session/…` 定位整段会话并可返回；旧的 `…/chat/…/message/…` 与选区授权继续有效；附件不代写提示词；原生文件夹选择置于前面；设置反馈在活跃对话框内 | `test_reference_browser.py`、`test_dsh_browser.py`、`test_dsh_sessions.py`、`test_native_picker.py`、真实签名更新验证 |

## 刻意保留的运行时边界

- 当前范围是这份本机历史中的普通 Claude Code 会话，不是 dsh 插件平台或其全部工具。DeepSeek 账户、队列/运行中注入（steer）、后台任务、会话间自动投递、云同步、独立交互式终端、远程节点、dsh 专属原始工具轨迹和插件视图不构造假实现。工作区是 Claude Code 的原生 cwd；拖动是排序，不跨工作区迁移原生会话。
- 历史与轨迹不显示未公开的推理正文、工具参数和原始输出；待审批的实际工具参数只临时显示在原生授权弹窗。已保存附件仅保留名称；没有文件内容可伪造预览。原生 ID 尚不存在时，复制 ID 给出本机 ID，并明确提示；复制链接始终使用稳定的本机 ID，不包含端口、访问令牌、文件路径、CLI ID 或正文。
- 原版 Claude Code CLI 2.1.185 实测支持已完成回合检查点。尚未生成新原生检查点的升级历史仍可继续、查看和归档，但不能伪造检查点；也不会通过复制显示记录、自动发一条消息或重新拼提示来建立原生分叉。原版 CLI 不支持目标位置时，发送失败并保持分支待续聊，不回退或自动重试。

- v1.7.0 的输入区增加原生 Skills 发现与调用、只读/手动审批/完全访问选择、原生工具授权弹窗。工具控制消息仍由 Claude Code CLI 解析和执行；不引入 dsh 后端、插件桥或额外系统提示词。手动审批只对 CLI 实际转发的主会话工具请求生效；子任务需要授权的操作由 CLI 拒绝。


## v1.7.1 输入与文件动作

- 输入框支持文件选择、拖放、浏览器图片粘贴和 Windows 资源管理器文件粘贴。附件通过 Claude Code 原生内容块或 `@` 文件引用进入同一回合，不拼接助理指令。
- 参照上游 `apps/web/tests/markdown-file-links.e2e.ts` 与 `apps/web/tests/context-menus.e2e.ts` 的文件交互：本机输出文件卡及已验证的 Markdown 文件链接可左键打开，右键弹出路径操作。CC Frontstage使用 Windows 默认程序和 Explorer 文件选中，不启动 dsh 后端。仅支持经本轮工具结果或文件变动核实的项目内输出；脚本等仅能定位。
- 权限选择取自本机 CLI，不复刻 DSH 后端权限。CC Frontstage附加的仅列原生权限，默认手动审批；`dontAsk` 不等于只读。

## v1.9 会话仪表和原生终端

- 普通图形对话不额外调用模型来计数。用 `result.usage` 计算单轮量，已恢复会话的累计 API 结算以最近 `modelUsage/total_cost_usd` 为准；主请求的消息 ID 去重，子任务不挤占主会话的上下文指示。无法读取窗口时不猜模型的上下文容量。
- 会话右栏有独立「原生终端」页。结构化生成只报告实时状态；空闲记录在原 cwd 中 `--resume`，已运行的后台任务先按原生 UUID 和 cwd 查询，交给 `attach` 的是 CLI 返回的短任务 ID（不是截取 UUID）。这两条路径都渲染原生 ConPTY 输出，不借 DSH 日志模拟 CLI。
- 项目菜单同步原生历史；后台只读额度卡固定在连接设置上方。参照 DSH 使用密度，不沿用其计划报价、插件账号或凭证。
