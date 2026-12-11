# 发布与更新维护

## 1.11.0 品牌过渡（确认后执行）

1. 仍使用原仓库，不另建同名旧仓库。登录有权限的 GitHub CLI 后，核对 `liuniang3/InkHarbor` 的 `repository.id`、公开状态和 v1.10.5 发行附件。通过 GitHub 仓库 Settings 改名成 `cc-frontstage`，或用 `gh repo rename cc-frontstage --repo liuniang3/InkHarbor`。核对新仓库 ID 相同，并确认从未登录的客户端访问旧发布/下载地址能跟随重定向读取 v1.10.5 签名清单。**不要重新注册 `liuniang3/InkHarbor`**，否则会破坏旧链接。
2. 改本地 `origin` 指向新仓库。把审计过的准确版本提交推送到 `main`，同一提交标记 `v1.11.0`。禁止强推、重写既有 tag 或修改已经发布的 v1.10.x。
3. `scripts/release-publish.ps1 -Directory <待发布目录> -NotesFile <说明>` 创建草稿。对照全部 10 个上传附件的 SHA-256 和尺寸，确认草稿与测试版本完全一致，再用 `gh release edit v1.11.0 -R liuniang3/cc-frontstage --draft=false --latest` 将它设为最新稳定版。
4. 从未登录的网络复核两个入口：旧 `liuniang3/InkHarbor` 最新版的 `update.json`、标签的 `update.sig`/`InkHarbor.exe`；新 `liuniang3/cc-frontstage` 的 `frontstage-update.json`/`.sig` 和 `CCFrontstage.exe`。仍用原固定公钥验证；在隔离 v1.10.5 副本实测在线升级、重启和保留合成会话，隔离新版复查最新版本。不要操作用户当前安装。如果旧 URL 重定向或清单验签异常，停止后续发布时间表，不改公开资产和签名根。

v1.10.x 固定旧产品名、仓库名、文件名及公钥。`InkHarbor.exe` 是与 `CCFrontstage.exe` 字节完全相同的兼容别名；旧、新客户端从同一最新稳定版读取两份独立签名。v1.11 及以后客户端只从新仓库读取新身份清单。由于旧客户端用 `latest/download/update.json`，**后续稳定版也须随附旧桥接三件套**，直到不再支持从 v1.10.x 直接跳版。它不等于旧仓库仍可改名或重新注册。就地更新后的旧 EXE 名仍可继续升级，使用新版 Setup 时才改成规范文件名。

## 构建与审计

1. 同步 `app_version.py`、`package.json` 和 `package-lock.json` 的纯数字版本号。用 `npm ci`、`npm run build`，在 Windows x64、Python 3.12／PyInstaller 6.22.3、Visual Studio C++ x64／Windows SDK、Unicode NSIS 3.x 上运行 `scripts/build-windows.ps1`。显式输入 `-SdkPackage` 可离线用已校验的 WebView2 SDK，`-MakeNSIS` 可指定编译器；`pywinpty` 固定为 3.1.2。构建会将精简的注册过渡程序嵌入应用，仅当注册过的旧安装就地升级时才用它更新桌面和开始菜单项。
2. `scripts/build-installer.ps1 -Directory <目录>` 构建安装器。用 7-Zip 单独提取 `CCFrontstage-install.tmp`，改名 `CCFrontstage.exe`。分别对源码（先 `scripts/build-desktop.ps1`）和提取的 EXE（`INKHARBOR_TEST_EXE`）运行 `python -m pytest -q tests`。桌面 UIA 需要登录且未锁屏的 Windows 桌面；卸载/快捷方式测试用单独注册表范围及目录，不能使用实际的当前安装。
3. 在原发布者 Windows 账号下运行 `scripts/release-sign.ps1 -ReleaseDirectory <目录>`，生成新旧两组清单和兼容 EXE。`scripts/package-release.py <目录>` 生成便携包。最后 `scripts/release-sign.ps1 -ReleaseDirectory <目录> -Packages` 签名安装器与便携包的 `downloads.json`/`.sig`。这是固定公钥验证的 SHA-256 分离签名，不是 Authenticode。
4. `scripts/audit-release.py --source . --assets <目录>` 核查 `PUBLISH_FILES.txt`、EXE、清单、嵌入程序及安装/便携载荷。Gitleaks 扫源码、待推送历史和十个附件，使用脱敏输出。签名候选可用 `scripts/verify-bridge-upgrade.py --old <官方v1.10.5已发布EXE> --release <目录> --work-dir <隔离目录>` 本地复验，不需要发布或接触用户的 CLI／GitHub 凭证，且不调用模型。不要打包工作区、测试截图、个人设置、会话、`.env`、CC Switch/Claude 配置或 GitHub 登录文件。

## 签名根与恢复

`update_pin.py` 只含公钥。原私钥在发布者 Windows 账号的不可导出 CNG 密钥库中，不改名、不导出、不为 CI 读取。若丢失密钥，停止常规发布；须经可信手工分发方可重新引导。正常发布只升级、不降级；回退也须以更高版本修补。网络需可达 GitHub 及发行附件，目录须可写。不要关闭安全软件或强制删除锁定中的 EXE。

任务栏图标测试：安装器单独安装按 `packaging/ccfrontstage.ico` SHA-256 前 16 位命名的 ICO，主 EXE 同时嵌入原始 ICO 以支持旧客户端原地更新。发布审计核对两份图标字节。隔离桌面回归检查 HWND 属性、快捷方式仅图标改变，以及引用正确时不再改写。不要用用户真实的快捷方式进行验收。
