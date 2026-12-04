# 墨港 InkHarbor

墨港是一个面向普通用户的 Windows 本地 CLI 工作台。**当前接入的是原版 Claude Code CLI**：聊天、续聊、思考深度和项目读取均由本机 `claude` 处理。它不是某个模型供应商的专属客户端，也不是新的模型 API 中转。未实现 Codex、OpenCode 等其他运行后端。

## 开始使用

1. 先安装并配置官方 Claude Code，确认原版 CLI 可以工作。可使用官方登录、自定义 HTTPS 兼容端点、受 CLI 支持的云平台，或自己的本机代理。无需在墨港中输入模型 Key。
2. 从 [GitHub Releases](https://github.com/liuniang3/InkHarbor/releases/latest) 下载 Windows 便携包，完整解压到可写目录，双击 **`InkHarbor.exe`**。不必安装 Python 或 Node.js。
3. 输入框下方会显示当前 CLI 连接；点它或「连接与设置」可核对详情。使用 CC Switch 时，选择任意可用的 Claude 配置，关闭自动故障转移后重新检测；未用 CC Switch 则无需安装它。能识别配置不等于账号或余额已验证，发送才会交给 CLI 并可能计费。

## 聊天、项目与隐私

- **项目文件夹**：在左栏或顶部选本地文件夹。它就是 Claude Code 的工作目录。不同项目的会话、草稿分开，续聊保留原目录；不存在的项目不会悄悄切换目录。普通对话不启用文件工具，项目模式仅启用 `Read`、`Glob`、`Grep`，不提供终端或写文件。只读工具不是系统级沙箱，仅选择可信项目。
- **思考深度**：输入框底部点「思考」，「自动」不传参数，手动档传 CLI 的 `--effort`。本机支持哪些档位由 `claude --help` 决定，实际模型可能拒绝较高档。「连接与设置」可以设置新对话的默认深度，不覆盖已有对话。
- **跨对话引用原消息**：在你或 Claude 的消息下点「复制消息链接」，粘贴到另一段墨港对话。在输入框点「定位原文」，或在已发送的消息里点引用，即可切到原项目并高亮那一条消息；「返回引用处」回到原位置或未发送草稿。链接只含本机历史中的会话和消息编号，不含文件路径、启动凭据或正文；无需发送提问来定位。标题改名、程序重启或本机端口改变均不影响已保存的链接；换一份历史库或删除来源会使链接失效。它不是浏览器地址、系统协议或公开分享链接。
- **需要 Claude 读到引文时**：默认不会向 CLI 提供原文或该内部地址。在草稿的引用旁选「预览并附上原文」，可在预览框选中一段，点「附到本轮草稿」，再发送；最多 4 段、每段 6,000 字。只附明确选择的正文，不附相邻消息、原附件或被引用的其他对话。引用会交给界面显示的当前 CLI 连接，并可能留在原版 CLI 的会话记录中；切换连接后须重新确认。
- **文本材料**：可添加或拖入 TXT、MD、CSV、TSV、JSON、LOG，每次最多 4 份、共 96 KiB。只选择文件夹不会上传整个目录，实际读取到并用于提问的内容可能发给服务商。支持流式显示、停止、刷新接回、改名和导出 Markdown。
- **切换供应商**：新对话不受固定品牌限制。每次发送重新核对所选 CLI 连接。已绑定的对话在端点、云平台或 CC Switch 配置 ID 改变时会停止；新建对话即可使用新连接，不会把旧历史自动交给另一家。网关背后的实际模型、同一端点换钥或代理内部临时改道无法完全识别。后台不替你改 CLI 或 CC Switch 配置。
- **本地存储**：新安装的数据默认在 `%LOCALAPPDATA%\InkHarbor`。本地数据库不是加密保险箱，原版 CLI 也会保存自己的会话。删除界面记录不等于删除原生 CLI 记录。页面只监听 `127.0.0.1`，请勿共享启动链接或实例凭据。

## 从旧名 PingDesk 升级

先退出所有旧工作台，再手动解压墨港，双击 `InkHarbor.exe`。如果新目录还没有历史而旧 `%LOCALAPPDATA%\PingDesk\history.sqlite3` 存在，程序沿用旧目录，保留历史、项目和 CLI 工作目录；不会复制账号或密钥。若已有新旧两份历史，不会自动合并。旧版没有记录对话的供应商，所以**第一次继续旧对话要确认接收方**；也可以取消并新建对话。旧版的独立测试历史不会自动混进普通历史；需要查看时，可在退出旧工作台后用 `InkHarbor.exe --data-dir "旧历史所在的完整目录"` 单独打开。

## 在软件内更新

点 **连接与设置 → 软件更新 → 检查更新**。有较新的 Windows 稳定版时，点「下载并安装」，再次确认。工作台验证固定公钥的 ECDSA P-256 签名、版本与 EXE 的 SHA-256，替换后重启；新版未能启动时尝试恢复旧程序。已有项目、历史和设置保留，未发送草稿不会随重启保留。程序正在生成时不会安装；请先退出其他运行中的实例。工作台不会在后台自行更新，也不更新 Claude Code 或 CC Switch。

本仓库是**私有**的。在线检查需安装 [GitHub CLI](https://cli.github.com/)，并用 `gh auth login --hostname github.com --web` 在自己的浏览器登录有仓库读权限的账号。不要向工作台提交 GitHub Token 或模型 Key。没有访问权限也能使用管理员提供的便携包，不影响正常聊天。更新只访问固定 GitHub 仓库，不发送项目与聊天内容。应用内的发布签名不是 Windows Authenticode 代码签名。

## 开发与维护

源码附有本地前端资源：在 Windows x64、Python 3.12+ 中运行 `python inkharbor.py`；独立测试可用 `--no-browser --data-dir <测试专用目录>`。前端改动后 `npm ci`、`npm run build`；打包见 `scripts/build-windows.ps1`。日常运行只需标准库和 Windows 原生 CNG。`routes.py` 识别原版 CLI 配置；`engine.py` 生成无 shell 的原生参数；`update_feed.py` / `update_crypto.py` / `update_install.py` 分别处理固定发布源、验签和替换恢复。

`python -m pytest -q tests` 测源码；设置 `INKHARBOR_TEST_EXE` 为编译后的绝对路径可复测发行版。测试使用 Edge、pytest、playwright、psutil、cryptography（仅测试）；原版 Claude Code 连接本机模拟服务，不消耗模型额度。维护流程及发版签名见 [RELEASING.md](RELEASING.md)。

前端实际采用 [assistant-ui](https://github.com/assistant-ui/assistant-ui)，交互参考 [OpenCode](https://github.com/anomalyco/opencode) 与 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)；它们不会代发模型请求。第三方声明在 `web/notices.txt` 与便携包中。
