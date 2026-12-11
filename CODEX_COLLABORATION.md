# Codex 桌面协作（1.12.0 候选版）

在 Claude 对话的详情侧栏选择 **Codex → 本会话启用**（也可输入 `/codex`）。粘贴 Codex 桌面会话的深度链接，点「确认关联并授权」。权限只给当前 Claude 会话；插件默认不启用。启用前已运行的 Claude 进程在下次正常启动时加载七个协作工具，不要为了加载插件停止正在工作的终端。

**查看与回报**：前端只投影已关联的桌面记录，默认 `checkpoint:20m`。完成、失败、中止、等待输入及 30 分钟没有进展会触发合并回报；两次自动唤醒至少间隔两分钟。`manual` 只显示，`final` 等关键事件，`watch:关键词` 另外关注匹配的阶段说明。单条可以手动转发。用户同时发消息时，可交付的回报作为可见附加内容放在后面；原生斜杠命令不改写。终端忙时待交付，写入确认后才推进游标。断电时无法判断的写入显示「结果未知」，请核对后再决定。

**桌面接入有三个层次**：

* 无需额外程序即可在面板中读取本机公开进度，并通过 Codex 自己的 `codex://threads/<id>`、`codex://new?prompt=…&path=…` 打开会话或准备新草稿。深度链接只准备草稿，不会假装已发送。可在面板中复制原文手动处理。
* 如需自动委派，打开面板里的「连接方式与桌面中继 → 显示中继配置」，只把片段放进**专用的、你信任的中继项目** `.codex/config.toml`。让该项目中的 Codex 桌面控制会话调用 `frontstage-desktop-relay` 的 `desktop_next` 领取任务：`send_message_to_thread` 只对任务给出的已授权会话使用；`create_thread` 只对已经在工作台确认的新建请求使用，应用用户给出的标题、模型和强度。调用桌面自己提供的工具成功后用 `desktop_receipt(id,ok=true,thread=新会话ID)` 确认。结果不确定则 `ok=false`，不要重发。如果该桌面会话没有原生管理工具，不要模拟身份，选择手动方式。中继会话须主动领取，不会被 Frontstage 擅自唤醒。它只收已经授权的动作，不是可执行任意系统命令的通道。
* 已有**自有、明确对外提供**桌面工具的 Windows 适配器，也可让 Frontstage 在启动时从 `CCFRONTSTAGE_CODEX_BRIDGE` 读取它的具名管道地址（`\\.\pipe\ccfrontstage-codex-<自己的标识>`）。协议为 4 字节小端长度 + UTF-8 JSON-RPC，`tools/list`、`tools/call {name,arguments}`，不需要冒用 Codex 调用方。识别 `list_threads`、`read_thread`、`wait_threads`、`create_thread`、`send_message_to_thread`；缺少等待能力时定时增量读。写请求被领取后从不自动重发。**本产品不扫描或调用 Codex 的私有控制管道，也不复用其他聊天的身份或凭证**。不启动外部 app-server；后台不依赖 Node。

**数据**：每个线程的事件、字节偏移、已交付序号、回执在工作台自己的 SQLite 库中；只看 Codex 标题索引及已关联的、由桌面产生的 rollout。首次从尾部建立基线，不会因为刚关联而重放旧通知。命令输出折叠、截断敏感内容。只采集对用户公开的摘要：原始推理和没有公开可见性标志的推理记录都不转发。不会读取账户鉴权文件或把真实聊天放进安装包。清理的是超过 30 天且不再待交付的事件缓存，不删除 Codex 历史。

[Codex 桌面公开深度链接](https://developers.openai.com/codex/app/commands) · [Codex MCP 配置](https://developers.openai.com/codex/mcp)。
