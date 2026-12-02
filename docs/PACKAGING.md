# 构建与发布

## 源码与仓库范围

Windows x64，Python 3.12–3.13；依赖版本锁定在 requirements.lock。
源码、tests、构建入口、必要的 tools 与功能和发布文档提交 Git。
tests 是离线回归测试，tools 保留构建与可重复验收入口；不放进免安装包。
历史设计/验收记录及一次性调试脚本仅保留本地并由 .gitignore 排除。
首页正在使用的截图保留；workspace、模型、游戏资源、缓存、build、dist、ZIP 均不提交源码仓库。

## 构建

1. 运行 Install-Dependencies.bat 准备 .venv。
2. 运行 Build-Portable.bat。脚本安装锁定依赖与 PyInstaller 6.19.0，下载固定的中英文 Vosk 模型，逐个实际加载验证，然后打包。
3. 下载进度显示已完成 MiB。下载失败会停止构建；再次运行重试。正式程序不会自动联网下载模型。
4. 每次输出新的 `dist/candidate-<唯一编号>/砰砰解析台/`，不覆盖已有便携版。必须分发整个目录，不用 onefile；保留控制台和 Qt 动态运行库。
5. tools/prepare_release.py 补齐使用说明、Python/项目许可、第三方声明、依赖锁、版本和逐文件 SHA256SUMS.txt。不要从用过的客户端目录发版；workspace 可能含设置、API 密钥和个人导出。

手动构建也**必须使用新输出目录**，不要对默认 dist 中已有的应用执行 `--noconfirm`：

```powershell
$stage = "dist/candidate-$([guid]::NewGuid().ToString('N'))"
.venv/Scripts/python.exe -X utf8 tools/prepare_models.py
if ($LASTEXITCODE) { throw '模型未就绪' }
.venv/Scripts/python.exe -m PyInstaller --clean --noconfirm --distpath $stage PengPengWorkbench.spec
if ($LASTEXITCODE) { throw '构建失败' }
.venv/Scripts/python.exe -X utf8 tools/prepare_release.py --output "$stage/砰砰解析台"
if ($LASTEXITCODE) { throw '发行清单生成失败' }
```

模型放在 pengpeng/models，spec 将其复制到 _internal/pengpeng/models。
缺模型时 spec 立即失败；不要跳过构建脚本的真实加载检查。
许可证在 licenses/VOSK_MODELS_APACHE-2.0.txt，随包复制到 _internal/licenses。

## 发布验收

在发布前运行 `.venv/Scripts/python.exe -X utf8 tools/verify_frozen_https.py "$stage/砰砰解析台"`。这一步在实际冻结的 EXE 中分别选择两条线路查版本：源码能够联网，并不能证明便携包已带齐 Python 的 HTTPS 依赖。

    .venv/Scripts/python.exe -m pytest -q
    node --check pengpeng/web/app.js
    node --check pengpeng/web/interaction.js
    node --test tests/interaction.test.cjs tests/scrolling.test.cjs
    .venv/Scripts/python.exe -X utf8 tools/gui_experience.py
    .venv/Scripts/python.exe -X utf8 tools/gui_experience.py --interactions
    .venv/Scripts/python.exe -X utf8 tools/gui_experience.py --upgrade
    .venv/Scripts/python.exe -X utf8 tools/verify_08.py
    .venv/Scripts/python.exe -X utf8 tools/verify_10.py
    .venv/Scripts/python.exe -X utf8 tools/gui_scroll11.py
    .venv/Scripts/python.exe -X utf8 tools/gui_first_run.py
    .venv/Scripts/python.exe -X utf8 tools/gui_speech_settings.py

使用独立工作区验证 EXE 首次启动、模型状态检查、中文路径和空格路径、真实语音识别、关闭进程清理。测试工作区、导出及日志须留在 .cache，不能混入发行目录。
`verify_08.py` 与 GUI 回归默认使用 `.cache/qa-05-workspace`；需本机已安装炉石，
该工作区需有相应测试缓存。`--upgrade` 覆盖原生滚轮动画、快速页签切换、旧错误隔离、
语音归属、重播、英雄配乐、战棋与衍生卡集合。更新弹窗采用受控响应，快照差分由
离线测试验证。新旧完整索引不足时不应通过伪造 NEW 来让验收“通过”。
可使用 --workspace、--quit-after、--screenshot 参数进行启动检查。
只清空开发工具 PATH 不等于全新 Windows 虚拟机验收，发布说明须准确描述已做的验证。

版本同步更新 pyproject.toml 和 pengpeng/__init__.py；标题栏与界面通过后端 app_version 统一读取。
通过验收后，按下节生成附件。GitHub Release 标签采用 v<版本>，正文仅使用 README 中去重后的本版更新日志；ZIP 上传到 Release，不提交 Git。

## 为软件内更新生成发布附件

用户在「资源与设置 → 软件更新」检查新版。**0.16.0 是第一个含更新器的版本**：旧用户需手动完整解压一次；从 0.16.0 升级至后续版本才可直接在软件内安装。源码运行只提供正式发布页，不替换开发文件。

### 保管签名身份

项目公钥为 `pengpeng/update-signer.cer`。对应私钥存放在**当前 Windows 用户 → 个人 → 证书 → PengPeng Workbench Update Signing v1**。请用 `certmgr.msc` 导出**带密码的 PFX**，离线备份；换发布机时导入至当前用户个人证书库。不要把 PFX 或密码放进仓库。丢失私钥后无法继续给已安装客户端签发更新。

已有公钥不要重建或更换；只有为从未发布过的独立发行渠道建立全新身份时，才运行 `tools/Initialize-UpdateSigner.ps1`。打包、源码运行和查看新版均不需要私钥，正式签发附件才需要。构建独立测试包时可令 `PENGPENG_BUILD_UPDATE_CERT` 指向测试目录中的 `update-signer.cer`，并在发版脚本使用 `--cert <同一个公钥>`。

### 从干净的候选目录发版

1. 选择刚准备好的干净候选。GUI 验收另建副本，或让 `--workspace` 指向候选外。**首次**正式引入更新器时，只需生成完整包与签名清单（以下沿用上面 PowerShell 的 `$stage`）：

   ```powershell
   .venv/Scripts/python.exe -X utf8 tools/make_update.py "$stage/砰砰解析台" --output "$stage/release"
   ```

   **以后的版本**传 `--base`，指向实际分发的完整 ZIP；可重复传入多个版本，各自生成补丁，共用一份签名清单。如果从网络取回，先对照正式 Release 的附件摘要。不要从同标签的源码重新打包当作基线。

   ```powershell
   .venv/Scripts/python.exe -X utf8 tools/make_update.py "$stage/砰砰解析台" --output "$stage/release" --base "D:/正式发行/PengPengWorkbench-v0.16.0-windows-x64.zip"
   ```

   两条命令只运行适用的一条。脚本核对候选的 SHA256SUMS 和内嵌公钥，比较实际发行文件，生成只含新增或变动文件的补丁，并签名目标版本、附件大小和摘要、完整目标文件清单。旧版独有文件不进入新版。跨过补丁基线将报价完整包；本地原件缺失或改动时会重新报价，须再次确认。

2. 用 `.venv/Scripts/python.exe -m pytest -q tests/test_portable_update.py tests/test_update_session.py` 检查选源、报价与下载；Windows 上另运行 `.venv/Scripts/python.exe -X utf8 tools/verify_portable_update.py`。后者用临时测试证书、两个小型程序包及实际 Windows 助手演练重启与失败回滚，结果写入 `.cache/portable-update-qa-*`，不需正式私钥。正式候选还需按上节实际启动界面验收。

   为真实候选验收时，用 `.venv/Scripts/python.exe -X utf8 tools/verify_portable_upgrade.py <上一版完整.zip> <签名附件目录>`，在隔离副本中通过当前界面准备补丁、重启冻结的目标 EXE 并检查工作区和启动回执，不需要发布到公网。0.15 自身并没有更新器，旧版用户首次仍需手动解压。

3. 建立 Release 草稿，将同一次生成的完整 ZIP、对应 `.sha256`、`update.json` 以及有基线时的 `PengPengWorkbench-v<旧版>-to-v<新版>.zip` 一起上传。核对标签和附件后再公开为最新稳定 Release。已发布的附件不要覆盖，修复后递增版本。国内镜像只代理公开下载，不需上传第二份，也不需香港服务器。

4. 发布后，在上一条冻结包验收命令末尾分别加 `--live mirror` 和 `--live github`。工具从同一旧版 ZIP 新建隔离副本，用原版 EXE 固定线路查版本、下载、重启。国内线路将公开 GitHub URL 接在 [gh-proxy.org](https://gh-proxy.org/) 后，不发送令牌。自动模式先试镜像，连接、传输或校验失败时可换直连；固定模式不换源。两路均用安装时内嵌的同一公钥验签。从 0.16.1 起，如果版本接口遇到限流，工作台改从同一条线路读取最新正式 Release 的签名清单。

### 更新失败时恢复

更新在 EXE 旁建立 `.pengpeng-update-<编号>`，下载并校验所有目标字节后才允许「重启并更新」。助手等原程序退出，只切换 EXE、`_internal` 和受管理的发行文档。默认 workspace、自定义工作区和 EXE 旁的其他文件保持原位；不要将自定义工作区放在 `_internal` 内。

成功后 `previous` 保存上版程序文件。未改动的大文件尽量使用硬链接，不支持时会复制；新版稳定后，可在退出时删除对应的更新备份目录。新版在显示窗口前异常退出时会恢复并启动原版。若断电、文件被占用或新版始终未能确认启动，先关闭该副本，查看更新目录的 `update-error.txt` 和 `helper.log`；最简单的恢复方式是把正式完整包解压到新空目录，再复制旧版 workspace 或指回原自定义工作区。

## 运行库许可

项目 MIT 不覆盖第三方二进制与游戏素材。保留 THIRD_PARTY_NOTICES.md、依赖元数据和许可。
Qt/PySide6 以动态库形式分发；FMOD 适用其自身许可。内置 Vosk 模型为 Apache 2.0。
压缩包不包含炉石资源、API 密钥或用户工作区。

0.11 的系统滚轮适配、未知时间叠放约定、分类修正及本机测量见 [SCROLLING_AND_AUDIO.md](SCROLLING_AND_AUDIO.md)。包内保留更新说明与这份技术说明。

0.11.1 内容重绘对照使用 tools/profile_scroll_paint.py；仅测试时启用本机临时调试端口，
启动步骤与 Paint 指标解释见 SCROLLING_AND_AUDIO.md，正式包不配置调试端口。

## 0.12 原生浏览器验收

默认主界面使用系统已安装的 Microsoft Edge WebView2 Runtime，Qt 官方插件随包。
Runtime 不复制进 ZIP；未安装时自动使用 Qt 兼容引擎。spec 显式收集 QtWebView
QML 模块、Qt6WebView/Quick DLL 和 Windows 插件，避免依赖开发机插件目录。

    .venv/Scripts/python.exe -X utf8 tools/gui_native12.py
    node --test tests/host.test.cjs tests/interaction.test.cjs tests/scrolling.test.cjs

旧 Qt 滚轮、绘制工具需在独立 PowerShell 中先设置 `$env:PENGPENG_RENDERER='qt'`。
原生工具会短暂在测试窗口内发送鼠标输入，退出恢复光标。新增原生 HWND 后，
必须检查实际卡图页和音频播放，不能只以进程启动成功作为包内插件验收。

## 0.13 验收补充

```powershell
.venv/Scripts/python.exe -m pytest -q
node --check pengpeng/web/detail.js
node --test tests/host.test.cjs tests/interaction.test.cjs tests/scrolling.test.cjs tests/detail.test.cjs
.venv/Scripts/python.exe -X utf8 tools/gui_detail13.py
```

同一 GUI 工具也需以 `PENGPENG_RENDERER=qt` 验证兼容引擎。它会在自己的窗口中
实际拖动详情边缘，检查 125% 界面倍率、保存、重开、键盘、英雄旧筛选和伊瑟拉配套试听。
截图/日志写入 `.cache/qa-13`。使用已有独立 QA 工作区，不使用发行目录保存测试设置。


## 0.14 语言验收

运行 `.venv/Scripts/python.exe -X utf8 tools/gui_languages14.py`，用独立 `.cache/qa-14/workspace`
连接实际客户端，验证无完整索引启动、中英字幕、双向联动、独立记忆、多语言试听和导出、
切卡取消。设置 `PENGPENG_RENDERER=qt` 可验证兼容引擎；结果写入 `.cache/qa-14`。
运行 pytest 覆盖注释表头、带换行字幕、异常文件隔离、初始化失败状态与偏好重启。

行内语言对应规则回归：`node --test tests/voice_locales.test.cjs`，覆盖随机分支、触发条件、缺失与歧义对应。

## 0.15 画廊与音量验收

先运行 `.venv/Scripts/python.exe -X utf8 tools/verify_gallery15.py` 建立独立画廊 QA 索引，
再运行 `.venv/Scripts/python.exe -X utf8 tools/gui_gallery15.py`，并设置
`PENGPENG_RENDERER=qt` 重复验证兼容引擎。覆盖高清图加载、缩放、平移、旋转、
RGB 切换、原尺寸 PNG 导出、来源报告、筛选记忆、语言排序和音量偏移保存。
运行 pytest 与全部 `node --test tests/*.test.cjs`；构建前实际加载两种内置语音模型。
便携包附带 GALLERY.md 与 0.15 更新说明。正式 ZIP 与 SHA-256 校验文件写入 dist，并上传至 GitHub Release；构建产物不提交 Git。

本机验证记录（2026-09-27）：206 项 Python 回归、19 项 JavaScript 回归通过；
原生 WebView2 与 Qt 兼容引擎均完成真实鼠标拖动、缩放、任意旋转、125% 布局、
RGB 切换、PNG 导出、语言排序与配套语音试听。实际客户端 6961 个资源包中收录
4330 张符合门槛的纹理（包含技术纹理，数量不等于完整插画数量）；原图解码尺寸
与索引一致，导出字节与完整 PNG 缓存一致。中英文内置识别模型真实加载通过。
此记录是当前开发机验证，不代表全新 Windows 虚拟机验收。
