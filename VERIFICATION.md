# 验收范围

墨港是供应商无关的 Claude Code 前端；不对未实测的供应商套餐做兼容承诺。测试使用隔离的临时目录、原版 CLI 与本机模拟服务，不分发真实用户的会话、模型回执或截图。

- `tests/test_routes.py` 覆盖 CLI 默认连接、原生云平台、不同自定义主机和前缀、本机代理、CC Switch 动态选择、路由变动与旧会话继续前确认。
- 文件夹原生选择器、同名文件分项目读取、会话恢复和设置、模型与思考档、附件、界面操作、安全边界另有端到端用例。
- `tests/test_updater.py` 验证 Windows CNG 签名、篡改拒绝、资产下载的媒体类型、组合文件段、下载不完整、哈希、版本和忙碌检查、安装失败回退、更新子进程的环境隔离。
- `scripts/verify_upgrade.py` 可以启动真实旧名 EXE，在模拟服务下迁移历史并确认续聊。`scripts/verify-private-upgrade.py` 需要授权的 GitHub CLI，在临时复制的墨港旧版上验证真实的检查、下载、重启和保留本机数据；它从不向模型供应商提问。

- `tests/test_references.py`、`tests/test_reference_browser.py` 覆盖历史 ID 迁移、用户和助手消息的复制、嵌套/跨项目跳转与精确高亮、返回草稿、改名重启、剪贴板和本机权限边界、已删除或错配的目标、显式附文、Unicode 选区和路由变更拒绝。使用真实 CLI + 本机模拟接收端，分开验证「只定位」与「明确选择引文」时原文是否离开当前会话。
- 私有 GitHub 在线升级验收还在旧版本中预置消息引用，在换成新 EXE 后从另一段会话点击引用，核对高亮的历史消息 ID，并返回引用处。

- `tests/test_sidebar.py` 验证项目、会话置顶及折叠的本机持久化和独立性、置顶不会改聊天时间/归属、删除对话清理置顶、保护侧栏接口、以及 Edge 的跨项目切换、搜索临时展开、草稿隔离和移动侧栏。附件相关用例验证空白发送不触发 CLI、不生成会话，不自动补写指令。

## v1.6.0 会话界面回归

- 按 [DSH_SESSION_MATRIX.md](DSH_SESSION_MATRIX.md) 对照上游界面。`tests/test_dsh_browser.py` 覆盖完整会话链接、回退草稿、失效目标、本地正文搜索、手动拖放、项目树、未读/归档、详情/轨迹、分叉菜单、窄屏和设置框前台反馈。`tests/test_native_picker.py` 还验证原生选择器可见、置顶、所属窗口正确、可选择/取消且无残留。
- `tests/test_dsh_sessions.py` 用真实 Claude Code CLI + loopback 夹具核对不调用模型的操作与实际原生分叉。会话先前的检查点不得看到来源之后的回合；还测试了独立续聊、归档中止、项目登记移除后的 cwd、会话链接不隐式附文及路由/鉴权边界。
- `scripts/verify-private-upgrade.py` 从 v1.5.0 临时副本走实际私库的签名更新，除项目、历史、置顶及折叠状态，还覆盖升级前写入的两种内部链接。测试与扫描均不需要模型 Key；GitHub 的下载只使用已授权的本机 CLI。

## v1.6.1 公开下载与更新

- 更新客户端直接匿名读取官方公开发行附件：从最新稳定版链接取清单，固定标签取签名与 EXE。不读取 GitHub CLI、账户访问令牌或模型凭据。拒绝非允许 GitHub 主机的跳转、错误文件段、不完整下载以及签名/哈希不匹配。
- `scripts/verify-private-upgrade.py --anonymous-client` 使用空 GitHub CLI 配置并移除 GitHub 访问令牌，验证实际发行端到端更新。旧正式 EXE 如果还依赖 gh，要用启用匿名传输的低版本隔离测试包跑该模式；正式旧版的回归可单独使用原先的已授权环境。

## v1.6.2 斜杠命令

- `tests/test_slash.py` 驱动真实 CLI 的结构化标准输入；核对 `/context` 的原生结果、不向消息端点发提问、不改写 CLI 会话，验证 `/compact` 的原生压缩事件、参数传递、连续命令及压缩后续聊。未支持的命令、材料、内部引用、归档与错误连接均不得透传。普通消息保持原禁用命令策略，并验证字面斜杠与路径。
- `tests/test_slash_browser.py` 验证 Edge 输入框的筛选、键盘/鼠标补全、中文输入法候选期间不发送、模型和思考深度快捷设置、草稿保护、生成与归档状态、窄屏菜单。使用隔离的原版 Claude Code 和本机模拟服务，不调用真实供应商。

## v1.7.0 Skills 与原生工具权限

- `tests/test_skills.py` 使用真 CLI 的 initialize 控制响应发现个人、项目、旧式命令和内置 Skill；验证无模型调用的列表、实际原生展开与参数替换、删除后的拒绝、项目隔离、项目连接配置防护、普通 Hooks/自动 Shell/额外配置没有随 Skill 加载，并验证与手动审批及原生子任务的组合。
- `tests/test_permissions.py` 使用真 CLI 和 loopback 模拟返回的普通本机文件工具请求，核对拒绝不执行、单次允许才执行、原已允许规则不绕过手动审批、完全访问确认、只读回退、重复授权拒绝、停止和连接变更时撤销等待授权、参数展示的长度与不可见字符保护。授权参数不会写进工作台历史。
- `tests/test_skills_permissions_browser.py` 核对动态命令筛选与刷新、直接输入 Skill、授权弹窗与文件副作用、刷新接回待审批、取消完全访问、按会话权限、移动版和旧有会话视图。所有模型请求指向隔离的 loopback 夹具，未使用用户的真实供应商或凭据。

- `tests/test_engine.py` 验证本机工作台监听范围固定为 loopback 的高端口并在端口冲突时重试，避免 Windows 自定义动态端口范围导致浏览器拒绝打开。


## v1.7.1 CLI 权限、粘贴及输出文件

- 使用隔离配置下的 Claude Code 2.1.337，验证六个原生档位，其中手动审批与不询问遵循原生许可规则，墨港只读仍独立。用无害的临时文件核对自动编辑、拒绝与单次批准、计划不写入、`dontAsk` 的允许和拒绝，以及完全访问确认。自动档验证 CLI 确实以该模式运行了普通回合，不代表测试能替代真实供应商的自动审批判断。
- 用真实 CLI 与本机模拟供应商验证同一回合中的原样文字、图片块、PDF 块和原生文件引用，以及多行 Skill 的参数与字面发送。浏览器覆盖拖放、图片粘贴、普通粘贴不被截获和不补写指令；Windows 桌面核对 Explorer 实际复制文件后在 Edge 中 Ctrl+V、Windows 位图粘贴、默认应用打开和 Explorer 选中文件。
- 验证文件动作的 API 鉴权、伪造路径/编号拒绝、脚本只定位、路径变化后拒绝、原生文件工具与 Shell 输出，以及跨会话历史的签名升级。不使用真实模型 Key 或用户文件作为测试数据。

## v1.7.2 光标处的斜杠命令

- `tests/test_slash_browser.py` 覆盖空格、全角空格、换行后的菜单，移动光标切换候选，非空选区不补全，键盘和鼠标保留前后正文，路径中的斜杠不误触发，以及按原文发送到真实 CLI 的隔离 loopback 验证。

## v1.7.3 AI 回复的 Markdown 与 LaTeX

- 参考 [DSH Web 的 MarkdownText](https://github.com/deepseek-ai/deepseek-harness/blob/841f76d3c51966375ebed9b25512ebce4ac02079/packages/client/ui-primitives/src/client/markdown/MarkdownText.tsx)：生成中不排版公式，结束后使用带数学扩展的语法；借用其 MIT 的反斜杠分隔符及单行展示公式 tokenizer。墨港保留 `react-markdown`、GFM、原始 HTML 和图片过滤、已核实文件动作、内部链接，不移植 DSH 自有的增量 AST renderer，也不改 CLI 输入或历史内容。
- `tests/test_markdown_browser.py` 在源码版和 Windows EXE 验证 Markdown、行内和块级公式、公式围栏、MathML、转义、金额和普通代码、无效及未闭合表达式、窄屏滚动、无 CDN 请求、刷新历史、内部定位和原文复制/导出；另用隔离的原版 Claude Code 和 loopback SSE 验证流式快照转入公式排版。
- KaTeX 禁用信任命令，所有公式字体都只由本机提供。构建白名单核对字体路径并带上 SIL OFL 字体许可，打包和发布审计拒绝多余的 Web 文件。测试不使用真实供应商或 Key。

## v1.8.0 桌面窗口

见 [桌面说明](DESKTOP.md)。Windows 测试检查真实 WebView2 窗口、任务栏窗口与快捷方式 AppID 一致、Relaunch 资源可解析、实际 Jump List 内容、原生托盘菜单、已有进程激活和草稿不丢、持久化关窗策略；通过已安装的原版 CLI 对本机夹具执行发送/续聊及附件，验证有生成时保护退出、隐藏窗口后生成完成，原生另存为的 Markdown 与回复一致。桌面化不替换 DSH 会话与公式回归。

## 1.9 会话工具与隐私验收

`tests/test_session_tools.py` / `tests/test_session_tools_browser.py` 使用隔离的原版 CLI 和仅限 loopback 的模型夹具，覆盖流式与最终 usage 去重、跨轮累计报价不重复相加、真 CLI 创建的项目会话导入/续聊、路径碰撞和子目录/旁支/归档/删除排除、启动刷新，以及登录额度解析、DPAPI 保存/轮换/失效/解除。原生终端测试既在前台 TUI 输入并验证退出后的图形历史，也实际启动一份后台 CLI、按任务编号 attach 并核实断开后 worker 仍然存活。移动/桌面断点下分别检查单一展开按钮，桌面端检查焦点。

PingCodes 官方订阅页和 API 可达性单独检查，未发送个人登录凭证。可达、匿名被拒绝及合成响应通过不等于真实账户数值验收或上游授权。正式版继续使用公开文件白名单、Gitleaks、解包扫描和 CNG 更新签名；不分发个人模型配置、额度凭证、截图或本机数据库。
