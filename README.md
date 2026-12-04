# PingDesk 1.2 · 本机 Claude 工作台

一个面向非程序员的 Windows 中文对话界面。双击打开默认浏览器，模型请求只由电脑上已安装的 **官方 Claude Code CLI** 发出。没有自建模型 API 转发，没有内置账号、Key 或飞书看板授权。

## 第一次使用

1. 双击 **PingDesk.exe**。本程序是本地 Windows x64 单文件版，不需要为工作台另装 Node.js 或 Python，不包含 Claude Code 本体。本次使用 Windows 11、Claude Code 2.1.185 和 Microsoft Edge 验证。
2. 若右上角显示「连接待设置」，点首页「设置连接」→「打开 CC Switch」，到 **Claude** 页选择自己的 **PingCodes** 配置。若还没有这项配置，先按服务商给你的 Claude Code 接入说明在 CC Switch 或原版 CLI 中配置；不要把 Key 填进聊天。若当前采用 CC Switch 本机代理，关闭其 Claude 自动故障转移。此动作由你决定；改变 CC Switch 的当前配置也会影响其他沿用该配置的 CLI。
3. 回到工作台点「重新检测」。配置识别后，关闭设置，输入问题并发送。「重新检测」只做本机检查，不消耗模型额度；点击发送才会把内容交给 CLI，并可能计费。显示「已配置」不是对账号余额、模型权限或服务在线的保证。
4. 验收真实账号时，选「跟随 CLI」，输入 **只回复：OK**。实际收到回答即验证该账号链路。无需提供任何密钥、浏览器登录信息或私聊内容。重复双击程序会打开同一个运行实例，不会重发消息。

## 使用 Now Coding 做独立验证（可选）

将 Windows 便携包**全部解压**，双击与 `PingDesk.exe` 同目录的 **`NowCoding-验证.cmd`**。它只是在这个进程中传入 `--verify-nowcoding`；不会替你切换 CC Switch，不会自动发消息。右上角显示「Now Coding 验证模式」后，发送才可能计费。随后双击 `PingDesk.exe` 仍然只接受 PingCodes。两种模式的对话、草稿、默认设置与实例锁分开，工作台的验证历史位于 `%LOCALAPPDATA%\PingDesk\verify-nowcoding`。

验证模式只接受 CC Switch 的 Claude 页所选 **Now Coding 全球加速**：设备选择与数据库中唯一当前项一致、官网和原生接入地址均为 `https://nowcoding.ai`、本机代理地址/端口与开启状态匹配、自动故障转移关闭。每轮发送前重新检查；同名配置若更换 ID，本进程也会暂停发送。不要在回复生成期间手动切换代理。不会根据截图余额断定服务可用，也不把 Now Coding 结果当作 PingCodes 订阅验收。

## 软件内在线更新

从 **1.2.0** 开始，打开 **连接与设置 → 软件更新 → 检查更新**。有新稳定版时，点「下载并安装」，确认后自动验证发布签名、替换程序并重启。保留已保存的对话、项目和设置；重启前请发送或另存未发送的草稿。如果还运行着另一个模式的工作台，请先退出它。1.1.x 没有更新入口，第一次需退出旧版，手动解压新版便携包，之后可在软件内升级。

发布仓库为 [liuniang3/PingDesk](https://github.com/liuniang3/PingDesk)。仓库是私有的：安装 [官方 GitHub CLI](https://cli.github.com/)，在自己的 Windows 账号下用 `gh auth login --hostname github.com --web` 完成浏览器登录，并确认该账号有仓库读取权限。不要将任何 Token 或模型 Key 填入工作台。已获授权也可直接到 [发布页](https://github.com/liuniang3/PingDesk/releases/latest) 下载便携包；未获授权者可使用管理员交付的文件。检查更新只访问固定的 GitHub 发布，不调用 Claude、不上传项目和聊天。不会后台自动下载安装，也不会改动 CC Switch 或 Claude Code。

工作台验证内置公钥对应的 ECDSA P-256 签名和 EXE 的 SHA-256，只安装较新的 Windows x64 稳定版。替换前备份原程序，新版不能正常启动时尝试恢复旧版；若 Windows 锁文件或不允许写入，会显示提示。该发布签名用于工作台更新链，不等于 Windows Authenticode 签名。维护者流程见 `RELEASING.md`。

## 日常操作

- **聊天及续聊**：Enter 发送，Shift+Enter 换行。回复逐段出现，可随时停止；刷新页面会重新接上仍在生成的回复。左侧可新建和搜索对话。重新打开后可以接着原来的对话继续问。
- **读材料**：点击「添加材料」或拖入文件，再简单说希望它做什么。支持 TXT、MD、CSV、TSV、JSON、LOG，推荐 UTF‑8；也可读带 BOM 的 UTF‑16。每次最多 4 份，转成 UTF‑8 后合计不超过 96 KiB。暂不支持 PDF、Word、图片、整目录或 OCR。选文件本身不发送，只在你点击发送后才传给 CLI。
- **保存结果**：可复制单条回答；右上角「…」可重命名、导出整段对话为 Markdown，或删除工作台记录。不同对话有独立的原生会话编号。首轮被打断且未完成时，下次从新的 CLI 上下文开始。
- **思考深度**：输入框底部的「思考」可选自动、低、中、高、超高、最高。界面只列本机 `claude --help` 宣告的档位；自动不传 `--effort`，其他档按原名传 `--effort low|medium|high|xhigh|max`。「连接与设置」中的「新对话默认思考深度」可设置全局默认值；不会覆盖已有对话。每次发送保存所选值，并在同一对话的下一轮或重开时恢复。具体模型可能限制档位；服务商可能拒绝或由 CLI 按模型能力处理。深度不是推理时长、字数或公开思维链的保证。
- **项目文件夹**：在左栏点「项目文件夹」，或点击顶部的文件夹名称。选择「浏览本机文件夹…」或粘贴完整路径。新建对话绑定该目录；续聊仍以它为 CLI 进程的真实 cwd。在不同项目间切换只改变当前视图，不搬移对话。列表只显示当前项目的历史，并在本机记住上次选择的项目。目录改名、失效或重定向会明确报错，不会悄悄改用普通对话。旧版对话保留原来的内部目录和原生会话 ID。
- **项目读取**：选择项目不上传或索引整棵目录。给 Claude 一个文件名即可让其用原生 Read、Glob、Grep 按需读取、查找；读取的内容可能发送给模型服务商。项目模式是只读工具配置，不是操作系统的安全沙箱；仅选择可信项目。普通对话仍不开放文件工具。两种模式都不开放 Bash、Edit、Write 或 MCP。
- **模型**：默认跟随本机 CLI；Sonnet、Opus、Haiku 三个选项只传入原生模型别名，具体可用模型与计费由你的套餐决定。
- **退出**：左下角「连接与设置」→「退出工作台」。关闭浏览器标签不会立刻杀掉正在生成的回复；没有活跃任务且 15 分钟没有工作台请求时服务自动退出。

## 隐私与边界

- 这是日常对话和只读项目助手，不是终端模拟器。无通用命令执行入口，不提供修改文件的工具，不加载项目插件或 MCP。项目能力采用原版 CLI 在当前用户权限下的只读工具，不是系统级文件隔离。
- 历史并非加密保险箱：本机用户数据目录 `%LOCALAPPDATA%\PingDesk` 保存工作台历史；原版 CLI 另行保存会话（包括实际发送的材料内容）。在工作台删除一条记录不等于清除 CLI 原生历史。真实发送的消息和材料会到达你选择的服务商。
- 仅绑定 `127.0.0.1` 随机端口，页面使用进程级随机凭证。不要分享打开后的地址、实例文件或本机数据目录。手机尺寸布局不代表可通过局域网共享使用。
- 检测通过用户配置/环境中的接入地址识别 PingCodes；若指向 CC Switch 的回环代理，会只读核对端口、Claude 当前供应商和自动故障转移设置。常规模式只识别已确认的 `https://api.pingcodes.cc` 根地址（允许结尾斜线）；不会因配置名字叫 PingCodes 就放行。旧版 CC Switch 配置结构、其他代理和未来的新域名若无法识别会停止，而不是猜测。工作台不替你选账号，不访问飞书卡片后台，不提取、展示或导入模型 Key。
- 同时只运行一轮，超过 12 分钟会停止。限流、认证失败、网络错误分别提示；工作台不自动重发失败的问题。模型不支持时可手动切回默认。若组织安全策略不允许运行未签名 EXE，请让管理员检查源码，不要关闭安全软件。

## 开发与复现

源码包含已构建的浏览器文件，无前端依赖安装也可启动：在项目目录执行 `python pingdesk.py`（测试用 Python 3.12）。使用对应测试参数 `--no-browser --data-dir <专用目录>` 可完全隔离工作台历史。需要重编前端时运行 `npm ci`、`npm run build`，依赖版本由 lockfile 锁定。Python 后端只有标准库。Windows 源码打包：安装 `pyinstaller==6.22.3` 后运行 `./scripts/build-windows.ps1`。

`ui/` 是 React 源码，`web/` 是可直接运行的本地资源；`engine.py` 负责识别原生 CLI、路由和解析流，`folders.py` 管理文件夹选择与路径验证，`service.py` 管理任务，`store.py` 管理工作台历史，`pingdesk.py` 负责本机服务和启动器。输入始终通过 stdin，不拼接 shell 命令。每轮实际调用参数可查看 `engine.py` 中的 `cli_args`：`--print --output-format stream-json --include-partial-messages`；首轮 `--session-id`，后续 `--resume`，非默认模型才追加 `--model`。不调用 Anthropic SDK，不以 OpenCode 或 DSH 代理模型请求。

### 测试

在安装了原版 Claude Code 和 Edge 的 Windows 机器运行。需要 `pytest`、`playwright` 与 Windows 原生选择器验收所需的 `psutil`（仅测试使用）。默认 `python -m pytest -q tests` 测源码；把环境变量 `PINGDESK_TEST_EXE` 设置为已构建 EXE 的绝对路径可复测发行包。默认不调用真实云端：`tests/offline_lab.py` 为每次验收创建独立临时的 CLI 配置、无效测试凭证、CC Switch 测试记录及只听回环的模拟供应商；模型进程是真实安装的 `claude`。生产版不含测试服务、测试账号或切换到模拟模式的开关。`scripts/host_preflight.py` 只读检查宿主真实配置，不发送对话。

只有要复做**计费**验收时，才手工运行 `python scripts/verify_nowcoding.py --confirm-live-nowcoding --exe <发行包EXE> --report <新的JSON文件>`（Windows，使用全新的报告路径）。它只允许指定路由，只发送最多两条测试消息，使用临时目录内的随机测试文件；失败不自动重试。仅用本次会话编号匹配代理回执，报告不写账号、Key、启动凭据或会话 ID。普通单元测试不调用它。验收范围见 `VERIFICATION.md`。个人会话的实测回执、截图与原始记录不随仓库分发。

### 上游参考

- 实际采用 [assistant-ui](https://github.com/assistant-ui/assistant-ui) 的外部状态运行时、对话流和消息组件；所有前端资源打包在本机，不需要 assistant-cloud 或 CDN。
- 交互参考 [OpenCode](https://github.com/anomalyco/opencode) 与 [DeepSeek Harness (DSH)](https://github.com/deepseek-ai/deepseek-harness) 的会话式工作方式；两者不参与模型调用。
- [原版 Claude Code 程序化运行](https://code.claude.com/docs/en/headless)；[CC Switch](https://github.com/farion1231/cc-switch) 保持自己的官方配置方式。
- 浏览器组件与打包运行时的第三方声明见 `web/notices.txt`，也可在界面「连接与设置 → 支持的材料与隐私」中查看。
