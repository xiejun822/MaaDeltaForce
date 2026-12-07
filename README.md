<!-- markdownlint-disable MD028 MD029 MD033 MD041 -->
<div align="center">
  <img alt="MaaDeltaForce LOGO" src="./resource/image/brand/maadf-logo-512.png" width="240" height="240" />

# MaaDeltaForce

  <p align="center">
    <em>✨《三角洲行动》特勤处后台自动化小助手 ✨</em>
    <br />
    <br />
    <a href="https://github.com/quensol/MaaDeltaForce/releases/latest"><strong>下载最新版</strong></a>
    ·
    <a href="./CHANGELOG.md">更新日志</a>
    ·
    <a href="https://github.com/quensol/MaaDeltaForce/issues">反馈 Bug / 提建议</a>
  </p>

  <p align="center">
    <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D7?style=flat-square&logo=windows" />
    <img alt="Language" src="https://img.shields.io/badge/Language-Python%203.11%20%2F%20Pipeline-3776AB?style=flat-square&logo=python&logoColor=white" />
    <a href="https://github.com/quensol/MaaDeltaForce/blob/main/LICENSE"><img alt="License" src="https://img.shields.io/github/license/quensol/MaaDeltaForce?style=flat-square" /></a>
    <br />
    <a href="https://maafw.com/" target="_blank"><img alt="MaaFramework" src="https://raw.githubusercontent.com/MaaXYZ/MaaFramework/refs/heads/main/docs/static/maafw.svg" /></a>
    <a href="https://github.com/quensol/MaaDeltaForce/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/quensol/MaaDeltaForce?style=flat-square&label=release&color=0B8A68" /></a>
    <a href="https://github.com/quensol/MaaDeltaForce/releases"><img alt="Downloads" src="https://img.shields.io/github/downloads/quensol/MaaDeltaForce/total?style=flat-square&color=0B8A68" /></a>
    <br />
    <img alt="Commit Activity" src="https://img.shields.io/github/commit-activity/m/quensol/MaaDeltaForce?style=flat-square&color=darkgreen" />
    <a href="https://github.com/quensol/MaaDeltaForce/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/quensol/MaaDeltaForce?style=flat-square&logo=github&color=darkgreen" /></a>
  </p>

基于 [MaaFramework](https://github.com/MaaXYZ/MaaFramework) 强力驱动！  
免装游戏本体 · 720p 后台云游戏收菜 · 实时最高时薪制造 · 开源免费 🎉

</div>

> [!Caution]
> 本项目**完全免费开源**，请务必仅从 [GitHub Releases](https://github.com/quensol/MaaDeltaForce/releases) 等官方渠道下载（每个版本均提供 `SHA256SUMS.txt` 校验文件）。切勿轻信任何二次打包、收费代售或第三方网盘来源，谨防捆绑木马或使用过期版本。

> [!Tip]
> 本项目正处于持续迭代中，内置**一键增量自动更新**与**软件内脱敏反馈**功能：
>
> - 遇到识别异常或功能建议，可直接在软件侧边栏点击「反馈」一键提交（自动脱敏、国内直连、无需 GitHub 账号），也可以前往 [GitHub Issues](https://github.com/quensol/MaaDeltaForce/issues) 反馈；
> - 欢迎各路大佬提交 PR，一起把 MaaDeltaForce 做得更稳、更好用！

---

## ✨ 功能一览

- ☁️ **免装本体 · 真后台运行不抢键鼠**
  - 内置轻量 720p 腾讯 START 云游戏外壳（Edge WebView2），通过 Win32 `PrintWindow` 后台抓帧 + `PostMessage` 后台交互运行；
  - 无需安装几十 GB 的游戏本体，公司电脑或轻薄本也能直接收菜，挂机时正常办公、刷剧、打别的游戏互不干扰；
  - 严格隔离 `DeltaForce CloudShell` 窗口标题，与 MaaEnd 等其他云游戏助手同时运行时互不冲突。
- 🚀 **全流程自动进特勤处**
  - 启动任务时自动拉起/连接 START 云游戏窗口，自动处理启动、加载、排队、进入烽火地带、跳过活动弹窗与 3D 备战室，直达特勤处制造页面。
- 📈 **联机实时最高时薪 & 价格风控熔断**
  - 接入 [moligod.com](https://moligod.com/) 实时特勤处制造行情，自动计算 **技术中心 / 工作台 / 制药台 / 防具台** 每小时净利最高的产品，完整适配新版「一键补齐清单」自动开造；
  - 内置**一键补齐价格风控熔断**：下单前自动核对实测补齐总价与估算成本/预估净利，若遇到突发扫货飙价（默认允许最多 25% 溢价且不跌破保底净利），自动按 `Esc` 放弃并顺延下一个备选，防止亏损下单；
  - 遇到未解锁、等级不足或市场买不到的条目时自动持久化排除并顺延下一个备选；同时支持自定义静态制造队列。
- ⏱️ **无人值守循环 & 自动退游省时长**
  - 开启「无人值守循环」后，4 个工作台造完只要距离下次收菜超过设定阈值（默认 `10 分钟`），自动通过 `Shift+Tab` 安全退出云游戏释放云游戏时长；
  - 快完工前（默认提前 `2.5 分钟`）自动重连上线收菜，轻松实现一天三收且不心疼云游戏时长；倒计时按绝对时间戳持久化，重启或休眠恢复后依旧准确。
- 🛡️ **零仓库售卖 & 满仓安全保护**
  - 软件**不包含任何进入仓库和售卖物品的逻辑**；
  - 领取产物时实时监测瞬时「仓库空间不足」提示，遇到爆仓只会自动跳过满仓工作台并继续其余部门，同时支持本地告警与飞书 / 钉钉 / 通用 Webhook 推送提醒手动清仓。
- 🖥️ **Windows 11 Fluent 桌面控制台**
  - 基于 `PySide6-Fluent-Widgets` 构建，提供总览仪表盘、4 制造台实时倒计时、4 档实时画面预览（最高 `每 1/3 秒` 进程内毫秒级抓帧，零写盘）、实时收益榜、可视化队列编辑器、面向普通用户的可读中文日志与系统托盘驻留。
- 🧭 **新手引导 · 安全增量热更 · 一键脱敏反馈**
  - 首次启动自带 6 步聚光灯新手引导（设置页可随时重看）；
  - 内置自动更新，便携版优先下载约 **500 KB** 增量热更包原地热替换并保留全部配置与云游戏登录态；强制优先官方源 `SHA256SUMS.txt` 校验（多镜像冲突拦截）、解压防 Zip Slip 路径穿越且覆盖失败自动回滚，自动适配本机代理与国内加速镜像；
  - 内置一键问题反馈，上传或导出前自动抹除日志与配置中的 `CNUID`、Windows 用户名、本机路径、Webhook/Token 密钥、邮箱与游戏聊天文本，绝不打包截图与云游戏登录态缓存。

---

## 🚀 食用指南（快速开始）

### 方式一：直接使用发布版（推荐普通用户）

无需安装 Python，无需配置任何环境，解压即用：

1. 前往 [GitHub Releases](https://github.com/quensol/MaaDeltaForce/releases/latest) 下载最新版本：
   - **便携版（推荐）**：`DeltaForceMaa-vX.Y.Z-win64-portable.zip`，解压到任意无中文/权限限制目录后双击 **`DeltaForceMaa.exe`**；
   - **安装版**：`DeltaForceMaa-Setup-vX.Y.Z.exe`，按向导安装即可。
2. 首次启动会弹出 6 步新手引导，按提示点击「启动云游戏外壳」，在弹出的 720p 腾讯 START 云游戏窗口中登录你的游戏账号（登录态会自动保存在本地）。
3. 回到控制台点击「**启动无人值守循环**」或「**单次收菜并制造**」即可全自动运行。

### 💡 运行环境要求

- **操作系统**：Windows 10 / Windows 11（64 位）
- **运行组件**：系统自带 Microsoft Edge WebView2 Runtime（Win10/11 默认已安装）
- **账号要求**：拥有腾讯 START 云游戏《三角洲行动》国服登录资格

---

## ❓ 常见问题

<details>
<summary><strong>🤔 找不到怎么启动 / 可以直接 git clone 跑吗？</strong></summary>

普通用户请直接前往 [Releases](https://github.com/quensol/MaaDeltaForce/releases/latest) 下载打包好的便携版 `.zip` 或安装包 `.exe`，解压后双击 `DeltaForceMaa.exe` 即可；仅在需要参与开发或自行构建时再克隆源码仓库。

</details>

<details>
<summary><strong>🛡️ 软件会动我的仓库或者卖东西吗？</strong></summary>

**不会。** 本项目只操作特勤处制造页面，代码中不包含任何进入仓库、整理或售卖物品的逻辑。若仓库已满，程序会自动识别提示、跳过满仓的工作台并发送提醒，由你本人上线手动清仓。

</details>

<details>
<summary><strong>⏱️ 为什么制造完后云游戏自己退出了？</strong></summary>

这是「无人值守循环」的**省时长保护机制**。当 4 个工作台都在制造中且距离最早完工超过 10 分钟时，软件会自动通过 `Shift+Tab` 安全退出云游戏释放时长，并在快完工前提前 2.5 分钟自动重连上线收菜。触发阈值和提前量均可在设置页按需调整。

</details>

<details>
<summary><strong>🐛 遇到卡住、识别不准或 Bug 怎么反馈？</strong></summary>

请直接点击软件侧边栏底部的「**反馈**」（或日志页右上角的「**反馈问题**」），简述现象后点击提交即可：
- 支持直传云端反馈服务（国内直连，无需注册 GitHub 账号）；
- 也可选择本地导出脱敏诊断 `.zip` 后附在 [GitHub Issues](https://github.com/quensol/MaaDeltaForce/issues) 中；
- 提交前会自动对日志与配置中的 `CNUID`、本机路径、用户名与 Webhook 密钥进行脱敏处理，且绝不打包截图与云游戏登录态缓存。

</details>

---

## ⚠️ 免责声明与风险提示

> [!Note]
> 本软件为第三方自动化工具，仅通过视觉识别与窗口消息模拟常规点击交互，用于简化《三角洲行动》特勤处的重复性收菜与制造操作。本软件**不会**读取或修改游戏内存、文件与网络封包，亦不包含任何局内战斗辅助功能。
>
> 本项目遵循 [MIT License](./LICENSE) 完全开源、免费，仅供个人学习与技术交流使用，请勿用于任何商业或营利性用途。

> [!Caution]
> 使用任何第三方自动化脚本工具均可能触发游戏运营商用户协议中的相关限制条款。**请在充分了解潜在风险的前提下自行决定是否使用，因使用本软件所产生的任何账号异常、收益损失或其他后果均由使用者自行承担，与本项目及开发者无关。**

---

## 💻 开发者指南

如果你想从源码运行、二次开发或自行构建 Windows 便携包，可以展开下方说明：

<details>
<summary><strong>展开：源码运行、打包构建与目录结构</strong></summary>

### 1. 源码开发环境运行

需要 Python 3.11（推荐使用 [uv](https://github.com/astral-sh/uv) 管理虚拟环境）：

```powershell
# 创建 Python 3.11 虚拟环境并安装依赖
uv venv .venv --python 3.11
uv pip install --python .venv\Scripts\python.exe -r requirements.txt

# 启动桌面 GUI
.\.venv\Scripts\python.exe gui_app.py
# 或直接双击根目录 start_gui.bat
```

### 2. 一键构建 Windows 免依赖便携包 & 增量热更包

需要已安装 `uv` 与 MinGW-w64（`gcc` / `windres`）：

```powershell
.\.venv\Scripts\python.exe -X utf8 tools\build_release.py --version 1.0.2
```

产物输出至 `release\` 目录，包含完整便携包 `DeltaForceMaa-vX.Y.Z-win64-portable.zip` 与轻量增量热更包 `DeltaForceMaa-vX.Y.Z-app-update.zip`。如需构建标准安装包，可使用 Inno Setup 6 编译 [DeltaForceMaa.iss](tools/installer/DeltaForceMaa.iss)。

### 3. 项目目录结构

```text
├── gui_app.py                  # Windows 11 Fluent GUI 主入口
├── maa_runner.py               # MaaFramework 命令行任务运行器
├── launch_cloud_shell.py       # WebView2 云游戏外壳启动器（支持 prod/dev 隔离）
├── capture_screen.py           # 后台截图与 PP-OCRv6 坐标诊断工具
├── cdp_controller.py           # CDP 远程调试控制器（dev 环境使用）
├── fetch_crafting_profits.py   # moligod.com 特勤处实时行情拉取模块
├── interface.json              # MaaFramework ProjectInterface V2 清单
├── config.yaml                 # 特勤处物品词典、基础坐标与匹配阈值
├── user_config.yaml            # 静态制造队列、保活/退游与满仓通知配置
├── CHANGELOG.md                # 语义化版本更新日志（自动联动 Release Notes）
├── agent/                      # MaaFramework CustomAction、自动更新与脱敏反馈模块
├── gui/                        # PySide6-Fluent-Widgets 桌面界面、新手引导与弹窗
├── resource/                   # Pipeline JSON、PP-OCRv6 模型、模板与品牌图标
├── cloud-shell/                # WebView2 云游戏外壳程序与注入脚本
├── cloudflare/                 # Cloudflare Worker + R2 脱敏反馈服务端
├── config/                     # MaaFramework 全局选项与排除清单
├── scripts/                    # 开发调试用辅助脚本
└── tools/                      # 便携包构建、Release Notes 生成与 Inno Setup 脚本
```

</details>

---

## ❤️ 致谢

### 开源项目与数据源

- [**MaaFramework**](https://github.com/MaaXYZ/MaaFramework) — 基于图像识别的跨平台自动化黑盒测试框架
- [**DeltaForceSS**](https://github.com/yi-zelin/DeltaForceSS) — 让我萌生了做一个更方便的特勤处自动化项目的念头，基础物品清单设计也深受启发（本项目已基于 MaaFramework 独立重写全部代码）
- [**MaaEnd**](https://github.com/MaaEnd/MaaEnd) — 使用云游戏进行后台自动化的思路来源于此
- [**PySide6-Fluent-Widgets**](https://github.com/zhiyiYo/PySide6-Fluent-Widgets) — 精美的 Windows 11 Fluent Design Qt 组件库
- [**PaddleOCR**](https://github.com/PaddlePaddle/PaddleOCR) — 高精度 PP-OCRv6 文字识别模型
- [**moligod.com**](https://moligod.com/) — 提供《三角洲行动》特勤处制造实时行情快照数据

### 贡献者

感谢所有参与开发、测试与反馈问题的朋友们！

[![Contributors](https://contrib.rocks/image?repo=quensol/MaaDeltaForce)](https://github.com/quensol/MaaDeltaForce/graphs/contributors)

---

## 🧾 开源协议

本项目基于 [MIT License](./LICENSE) 开源。

---

## ⭐ Star History

如果 MaaDeltaForce 帮你彻底告别了定闹钟收菜的折磨，不妨点个右上角的 **Star** 支持一下！⭐

<a href="https://www.star-history.com/?repos=quensol%2FMaaDeltaForce&type=date&legend=top-left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=quensol/MaaDeltaForce&type=date&theme=dark&legend=top-left" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=quensol/MaaDeltaForce&type=date&legend=top-left" />
    <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=quensol/MaaDeltaForce&type=date&legend=top-left" />
  </picture>
</a>
