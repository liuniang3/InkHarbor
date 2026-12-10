# 发布与更新维护

## 日常发布

1. 在原发布者的 Windows 用户账号下，使用 GitHub CLI 登录有本仓库发布权限的账号。自 v1.6.1 起，安装端匿名访问公开发布，不需要登录 GitHub。**不要设置模型 Key、GitHub Token 或 CI 签名密钥给打包脚本**。
2. 同步修改 `app_version.py`、`package.json` 和 `package-lock.json` 的项目版本，只用递增的 `MAJOR.MINOR.PATCH`。稳定版没有预发布后缀。运行 `npm ci`、`npm run build`；在 Windows x64 用 Python 3.12 和 `pyinstaller==6.22.3` 运行 `scripts/build-windows.ps1`。需有 MSVC C++ x64、Windows SDK；原生宿主使用校验 SHA-256 的固定 WebView2 SDK，无需向用户分发编译工具。可用 `-SdkPackage` 离线提供 NuGet 包。
3. 运行 `python -m pytest -q tests`。以 `INKHARBOR_TEST_EXE` 指向新 EXE，再运行同套回归。桌面 UIA 用例需要登录、未锁屏的交互式桌面及 pywin32、pywinauto；运行前先 `./scripts/build-desktop.ps1` 编译源码宿主。测试依赖有 pytest、playwright、psutil、cryptography（仅测试动态生成无关的签名夹具）。不应为发更新而读取或调用用户模型账号。
4. `./scripts/release-sign.ps1 -ReleaseDirectory <包含InkHarbor.exe的目录>` 生成 `update.json` 与原始 64 字节 `update.sig`。私钥只在原机器的 Windows CNG 当前用户密钥库中，设为不可导出；脚本比较已提交的公钥并在不匹配时拒绝签名。没有 `.pem` 或其他私钥文件可供上传。新终端不要重新初始化来替代已有密钥。
5. 在装有 Unicode NSIS 3.x 的 Windows 上运行 `./scripts/build-installer.ps1 -Directory <发布目录> [-MakeNSIS <makensis.exe>]` 生成当前用户安装版。审计机需 7-Zip 来解包核对安装器内唯一应用载荷与签名哈希。在未安装墨港的测试账户运行 `python scripts/verify-installer.py --release <发布目录> --old <旧版EXE> --confirm-test-shortcuts`，会暂时使用、随后还原该账户快捷方式。再生成便携包：`python scripts/package-release.py <发布目录>`，它会重新验签、验证哈希并只打包白名单内容。接着运行 `./scripts/release-sign.ps1 -ReleaseDirectory <发布目录> -Packages`，用同一 CNG 密钥为安装包和便携 ZIP 生成单独的 `downloads.json` 与 `downloads.sig`。这是包哈希的分离签名，不是 Authenticode；不会改动旧版验证的 `update.json`。在**干净目录**核对 `PUBLISH_FILES.txt`，运行密钥扫描；用 `git ls-files` 人工复核清单。扫描并检查实际发布包，不要打包工作区、构建日志、个人指引、聊天记录、`.env`、CC Switch/Claude 配置或 GitHub 登录文件。
6. 确认 Git 只包含发布所用的干净源码，提交到 `main`，创建相同版本标签（如 `v1.5.0`）并推送。生成候选草稿：`./scripts/release-publish.ps1 -Directory <发布目录>`。然后到 GitHub 检查草稿，或执行 `gh release edit v1.5.0 -R liuniang3/InkHarbor --draft=false --latest` 完成晋升。以实际版本号替换示例。脚本拒绝将已存在的标签资产覆盖。不要修改或替换已发布版本，应以更高版本更正。
7. 在不登录 GitHub 的独立环境里，从「软件更新」检查一次；条件允许时，在临时复制的旧版上点安装，并验证重启后的版本号与 `history.sqlite3` 中的已保存记录。升级不会修改 CLI/CC Switch。记录核对的版本、返回码和哈希；不要记录凭据。

## 签名根与恢复

仓库中 `update_pin.py` **仅是公钥**。不公开发布者密钥库或为 CI 解开不可导出限制。本机丢失、重装系统或者失去原 Windows 用户密钥后，不应伪称新密钥可以验证旧版：停止常规发布，公告并通过可信手工分发重新引导。对保有旧签名能力的计划轮换，应先用旧密钥签发包含新公钥的过渡版，再退休旧密钥。所有版本仅升级、不降级；紧急回退应给修复版本分配更高版本号。Windows 更新依赖可写的解压目录、能访问 GitHub 及其发行附件的网络。不要关闭安全软件或强制删除锁定中的 EXE。

构建 1.9.x 原生终端：发布用 Python 环境安装 `pywinpty==3.1.2`；构建及审计会拒绝缺失的 ConPTY 组件。不得将本地数据目录、DPAPI 凭证或终端输出用作发布测试素材。
