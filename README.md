<p align="center">
  <img src="docs/app-icon.png" width="112" height="112" alt="Antigravity Usage Bar 应用图标">
</p>

<h1 align="center">Antigravity Usage Bar</h1>

<p align="center">
  在 <strong>macOS 菜单栏</strong> 或 <strong>Linux 终端（CLI / TUI）</strong> 实时查看 Antigravity Token 用量、任务调用过程与当前登录账号。
</p>

<p align="center">
  <code>macOS 15+ 原生 SwiftUI</code> · <code>Linux 终端 256 色 TUI &amp; CLI</code> · <code>默认纯本地只读</code> · <code>可选自托管拼车看板</code>
</p>

---

## 效果预览

### macOS 菜单栏面板

全新悬浮卡片界面，自动跟随系统深浅色，支持数字滚入、走势图悬停逐时段检视、时间范围与「模型 / 任务 / 来源」切换、子 Agent 逐轮调用过程展开，以及统一账号弹窗与独立设置页。

<p align="center">
  <img src="docs/macos-panel-demo.gif" width="400" alt="macOS 菜单栏面板动画演示：包含开场数字滚入、悬停走势检视、7 天切换、任务与子 Agent 展开、App 与 CLI 来源拆分、账号弹窗与设置页">
</p>

<table>
  <tr>
    <td align="center" width="33.3%">
      <img src="docs/menu-bar-preview.png" width="260" alt="macOS 深色总览：总 Token、输入输出缓存构成条、每小时走势与可读模型排行"><br>
      <sub><b>深色总览与模型排行</b><br>统一 K/M/B/T 单位，悬停查看精确原值</sub>
    </td>
    <td align="center" width="33.3%">
      <img src="docs/menu-bar-tasks-preview.png" width="260" alt="macOS 任务过程视图：展开主任务、子 Agent 分组与逐轮工具调用时间线"><br>
      <sub><b>任务与调用过程</b><br>父子 Agent 归组，展开查看每轮工具明细</sub>
    </td>
    <td align="center" width="33.3%">
      <img src="docs/menu-bar-light-preview.png" width="260" alt="macOS 浅色外观：自动跟随系统深浅色切换"><br>
      <sub><b>系统浅色外观</b><br>自动跟随 macOS 深浅色无缝切换</sub>
    </td>
  </tr>
</table>

### Linux 终端交互式仪表盘（CLI / TUI）

支持大号粗线框数字滚动、小时/按日梯度走势图、逐时段游标检视、`K/M` 与精确个位一键切换、按任务展开主会话与子 Agent 逐轮调用过程，以及侧边快捷键抽屉。

<p align="center">
  <img src="docs/linux-tui-demo.gif" width="820" alt="Linux 终端仪表盘动画演示：包含大号数字入场、走势游标、K/M 与精确切换、任务逐轮调用过程及快捷键抽屉">
</p>

<p align="center"><em>以上界面截图与动画演示均使用模拟数据生成。</em></p>

---

## 核心特性

- **专业统一的 Token 单位**：macOS 与 Linux 全界面（总览、输入/输出/缓存拆分、排行榜、走势图 Y 轴）统一采用 `K / M / B / T` 紧凑单位，同时支持一键切换精确个位（macOS 点击总数字或在设置中切换 + 全字段悬停原值；Linux 仪表盘 `U` 键与 `--exact` 参数）。
- **模型调用与工具调用拆分**：明确区分「模型调用（`PLANNER_RESPONSE` 轮次）」「工具调用（`tool_calls` 次数）」与「用户提问（`USER_INPUT` 次数）」，避免任务内多步并行工具调用带来的口径困惑。
- **任务与子 Agent 调用过程可查**：只读结合 `conversation_summaries.db` 获取真实会话标题与父子关系，自动将子 Agent 归入所属主任务汇总（无重复计数）；点击/回车可展开逐轮调用明细（时间、`#step`、模型、入/出/缓 Token 及去重工具列表）。
- **原生双端体验**：macOS 采用 SwiftUI + AppKit 状态栏 + ServiceManagement，面板跟随系统深浅色；Linux 采用单文件 Python 3（仅用标准库 `curses` + `sqlite3`），无第三方依赖，自适应宽屏/竖排/窄终端与 SSH 远程连接。
- **本机账号显示与隐私安全**：通过本机回环读取当前运行的 Antigravity 显示名与邮箱（App 与 CLI 共用同一登录账号，用量统计仍按 App / CLI 独立拆分）；默认全部用量日志与数据库仅在本地只读处理、不上传外部服务器。
- **可选远程推送与自托管拼车看板**：默认关闭、纯本地运行；开启后可在 macOS 设置页或 Linux `agy-usage sync` 中向自建服务器定时推送聚合后的 Token 用量（窗口汇总 + 48 小时/90 天时间桶，不含任务标题与对话内容）、账号与设备信息及可选的本机实时余量快照。接入看板后还可按需开启**本机自定义预算拦截（全局 Hook · 仅普通会话）**，在超额前提醒并在达到预算上限时自动暂停新普通会话请求。仓库内置开箱即用的轻量看板服务，详见下方 [自托管拼车看板（Panel）](#自托管拼车看板panel)、[Panel 部署说明](Panel/README.md) 与 [远程用量推送协议规范](docs/remote-push-protocol.md)。

---

## macOS 使用与安装

### 使用说明

启动后点击菜单栏仪表图标即可打开面板：

- **时间范围**：支持「今天」「7 天」「30 天」「全部」（键盘 `1`–`4`），按 `Asia/Shanghai` 日历统计；今天按小时汇总，其余按天汇总，「全部」超过 45 天时按周汇总。
- **走势联动**：鼠标在柱状图上悬停滑动，总数字、输入/输出/缓存构成条和调用次数会切换到该时段。
- **单位与精度**：默认显示 `K / M / B / T`，鼠标悬停任意数字可看精确个位；点击总数字或在「设置 → 数字格式」中全局切换。
- **三维度明细**：在「模型」「任务」「来源」之间切换；在「任务」页签点击任意任务可展开该任务的 Token 拆分、子任务分组与逐轮调用过程。
- **自动刷新与登录启动**：每 5 秒增量检查日志与 SQLite WAL 变化，账号每 30 秒检查一次，点击右上角刷新按钮或按 `⌘R` 可立即更新；点头像查看当前登录账号（App 与 CLI 共用同一账号）。「登录时启动」在设置页（`⌘,`）中，由 macOS `SMAppService` 管理。
- **菜单栏今日用量**：默认在仪表图标旁显示今日 Token，有新用量时指针摆动一次；可在设置中关闭。
- **应用内一键更新**：支持从 GitHub Releases 自动或手动检查新版本；发现新版本后可直接点击面板提示或「设置 → 更新 → 立即更新」，自动完成下载、SHA-256 与签名校验、替换应用包及重启，无需重新下载 DMG（可在设置中关闭自动检查）。
- **本期（周配额重置周期）**：macOS 面板首位提供「本期」Tab。远程推送配置有效时默认拉取团队周期汇总，显示订阅池总量、重置倒计时、成员占本期总用量比例与周额度占比。服务端暂不支持或网络不可用时使用本机周期统计与本地缓存，纯本机模式默认打开「今天」。
- **远程推送到自定义面板**：在「设置 → 远程推送」中开启并填写完整接收 URL（支持可选 Bearer Token、成员备注、设备备注与 `1 / 5 / 15 / 30 / 60 分钟` 推送周期），支持 **「一键导入」**（识别剪贴板中的 `agy-sync://` 链接 / JSON / CLI 命令，并支持浏览器点击 `agy-sync://` 协议链接确认导入）、**「复制导入链接」**、「立即推送」测试与复制 JSON Payload 示例；配置与密钥保存在用户私有 `0600` 文件中。
- **本机超额拦截（普通会话）**：接入看板后，可在「设置 → 远程推送 → 本机超额拦截（普通会话）」中一键点击 **「开启本机拦截」 / 「卸载本机拦截」**（注册至 `~/.gemini/config/hooks.json`，仅覆盖 App / CLI 普通会话，不覆盖子代理），查看当前面板策略水位与最近拦截时间，切换断网或策略过期时的兜底行为（默认 `open` 放行，可切换为 `closed` 拦截），并支持点击「立即刷新策略」。该拦截为本机自律护栏，与 Google 原生配额互相独立。

### 直接下载 DMG 安装（推荐，无需 Xcode）

需要 **macOS 15 或更新版本**（Universal 通用安装包，同时支持 Apple Silicon 与 Intel Mac）。

1. 前往 [GitHub Releases](https://github.com/JidaDiao/antigravity-usage-bar/releases/latest) 下载最新的 `Antigravity-Usage-Bar-<version>-macOS.dmg`。
2. 双击挂载 `.dmg`，将 `Antigravity Usage Bar.app` 拖入 `Applications` 文件夹（升级时先退出旧进程再覆盖）。
3. 首次打开说明：当前安装包使用免证书 ad-hoc 签名（未经过 Apple Developer 公证），从浏览器下载后首次启动可能会触发 macOS Gatekeeper 提示。可在「系统设置 → 隐私与安全性」点击「仍要打开」，或在终端执行一次：

```sh
xattr -cr "/Applications/Antigravity Usage Bar.app"
open "/Applications/Antigravity Usage Bar.app"
```

### 从源码构建或本地打包 DMG

需要 **macOS 15 或更新版本** 和 **Xcode 16 或更新版本**。

```sh
git clone https://github.com/JidaDiao/antigravity-usage-bar.git
cd antigravity-usage-bar

# 方式一：一键编译并生成通用 .dmg（输出到 dist/）
./scripts/build-dmg.sh

# 方式二：直接编译 Release .app
build_dir="$(mktemp -d "${TMPDIR:-/tmp}/antigravity-usage-bar.XXXXXX")"
xcodebuild -project AntigravityUsageBar.xcodeproj -scheme AntigravityUsageBar \
  -configuration Release -destination 'platform=macOS' \
  -derivedDataPath "$build_dir" build
```

复制到 `~/Applications` 并启动（升级时先退出旧进程再覆盖）：

```sh
pkill -x "Antigravity Usage Bar" || true
mkdir -p "$HOME/Applications"
app="$HOME/Applications/Antigravity Usage Bar.app"
rm -rf "$app"
ditto --noextattr --norsrc "$build_dir/Build/Products/Release/Antigravity Usage Bar.app" "$app"
open "$app"
```

也可用 Xcode 打开 `AntigravityUsageBar.xcodeproj`，选择 `AntigravityUsageBar` scheme 运行或通过 **Product → Test** 执行测试。

---

## Linux 终端版本（CLI / TUI）

### 安装与后台服务

需要 **Python 3.9 或更新版本** 和系统 `tzdata`（无任何第三方 pip 依赖）。交互式仪表盘使用标准库 `curses` 与 UTF-8 终端；启用后台缓存服务时需 `systemd` 用户会话。请使用运行 Antigravity 的同一 Linux 用户安装：

```sh
mkdir -p "$HOME/.local/bin" "$HOME/.config/systemd/user"
install -m 0755 Linux/agy_usage.py "$HOME/.local/bin/agy-usage"
install -m 0644 Linux/agy-usage.service "$HOME/.config/systemd/user/agy-usage.service"
systemctl --user daemon-reload
systemctl --user enable --now agy-usage.service
```

> 升级旧版安装后，如手动覆盖脚本，请执行 `systemctl --user restart agy-usage.service`；若使用 `agy-usage update`（或在 TUI 中按 `V`），更新完成后会自动校验 SHA-256、原子替换脚本并在后台服务运行时自动重启。

### 交互式仪表盘快捷键

将 `$HOME/.local/bin` 加入 `PATH` 后直接运行 `agy-usage` 即可进入全屏交互式仪表盘（后台服务未启动时自动回退直读本机日志；设置环境变量 `AGY_NO_UPDATE_CHECK=1` 可关闭 TUI 启动自动检查更新）：

| 按键 | 操作 |
| --- | --- |
| `1` – `4` | 切换今天 / 7 天 / 30 天 / 全部 |
| `S` | 筛选全部来源 / App / CLI |
| `U` | 切换 `K/M/B/T` 紧凑单位与精确个位显示 |
| `Tab` | 在「用量走势 / 调用过程」与「Token 排行」之间切换焦点 |
| `←` `→` / `h` `l` | 走势焦点：逐时段检视明细；排行焦点：切换 模型 / 任务 / 来源 |
| `↑` `↓` / `k` `j` | 排行焦点：上下选择条目；调用过程焦点：上下滚动步骤与子任务 |
| `Enter` | 模型/来源：只看选中项走势；任务：展开该任务的「调用过程」视图 |
| `R` | 立即刷新用量与登录账号 |
| `V` | 检查更新；发现新版本时一键下载校验、替换并重启仪表盘 |
| `?` | 打开/关闭侧边快捷键抽屉 |
| `Esc` / `Q` | 关闭抽屉 / 退出钻取返回全部 / 退出仪表盘 |

### 命令行一次性查询与 SSH 远程查看

```sh
agy-usage                          # 启动全屏 256 色交互式仪表盘（默认今天）
agy-usage --range 7d --source app  # 指定初始时间范围与来源
agy-usage --plain                  # 一次性紧凑文本报告（含按模型 / 按任务 / 按来源）
agy-usage --plain --exact          # 一次性精确个位文本报告
agy-usage --range all --json       # 输出 JSON（含 overall、models、sources、tasks）
agy-usage account                  # 查看当前本机 Antigravity 登录账号（App 与 CLI 共用）
agy-usage account --json
agy-usage sync import 'agy-sync://v1?...' --push  # 一键导入推送配置（支持链接/JSON/--file/stdin）并立即测试推送
agy-usage sync export                             # 导出当前推送配置为 agy-sync:// 链接（不含本机 device_id）
agy-usage sync config --enable --url https://panel.example.com/api/v1/usage/push --interval 5
agy-usage sync status              # 查看远程推送配置与最近同步结果
agy-usage sync push --dry-run      # 仅打印完整推送 JSON Payload（不发网络请求）
agy-usage sync push                # 立即推送一次
agy-usage guard install            # 安装并启用全局 Hook 熔断器（支持 --fail-mode open|closed）
agy-usage guard status             # 查看 Hook 安装状态、本地策略缓存与最近拦截
agy-usage guard check              # 主动向面板拉取最新策略并刷新本地缓存
agy-usage guard verify             # 干跑本地 Guard 脚本，校验输出合法性与响应耗时
agy-usage guard uninstall          # 卸载本机拦截 Hook（保留用户原有的其他 Hook）
agy-usage update --check           # 仅检查 GitHub Releases 是否有新版本（支持 --json）
agy-usage update                   # 自动下载、校验 SHA-256、替换脚本并重启后台服务
agy-usage --version                # 查看当前 CLI 版本
```

使用 Mac App 的 **Connect over SSH** 连接远端开发机时，用量日志写在 Linux 用户的 `~/.gemini`。在远端安装 `agy-usage` 后，即可直接通过 SSH 别名查看（若远端使用 Bash，建议将 `$HOME/.local/bin` 的 `PATH` 导出放在 `~/.bashrc` 交互式检查之前）：

```sh
ssh -t devbox agy-usage
ssh devbox agy-usage --range 7d --plain
ssh devbox agy-usage account
```

后台服务每 5 秒刷新一次快照；启用本机拦截后，后台服务还会监听 Hook 触发信号，并在用量接近阈值时按面板策略自动加快同步频率，TUI 顶栏也会同步提示预警/拦截状态。如需在断开最后一个 SSH 会话后继续保持采集，可执行 `loginctl enable-linger "$USER"`。常用服务管理命令：

```sh
systemctl --user status agy-usage.service
systemctl --user restart agy-usage.service
systemctl --user disable --now agy-usage.service
```

---

## 自托管拼车看板（Panel）

仓库内 `Panel/` 目录提供了一套开箱即用的自托管拼车看板，适合多设备自用，也适合和熟悉的朋友、家人一起合租 / 拼家庭组时统一查看消耗。

### 设计初衷与使用边界

做这个面板的初衷很简单：几个人合用一个或多个 Antigravity / Google AI 订阅池时，各自都在自己电脑上开发，很容易出现“大家都不确定这 5 小时或这周已经用了多少”“月底不好意思开口算账”的尴尬。面板的目标是把大家的聚合消耗摆到明面上，让小圈子**透明看数、心里有底、友好 AA**。

> [!IMPORTANT]
> **先说清楚边界：这套面板只能防君子，不能防小人，强烈建议仅在彼此信任的熟人、朋友或家庭组之间使用。**
>
> 所有用量均由各成员客户端读取本机日志（`transcript_full.jsonl`）主动汇总上报，可选的实时余量也是由客户端本机回环读取。它不是中转代理网关，**服务端无法核验上游真实扣费，也无法从远端强行封禁调用**——如果有人刻意关闭推送、删除/修改本地日志、卸载本机 Hook 或换用未上报设备，面板是拦不住的。
>
> 自 `v1.4.0` 起新增**可选的客户端本机自定义预算拦截（全局 `PreInvocation` Hook）**，需由成员主动在本机开启，**仅覆盖 App / CLI 普通会话（不含子代理），仅作防止“不知情超支”的熟人自律护栏，且与 Google 原生基础限额互相独立**。因此这套面板只适合**基于互信的透明度、自觉自律与友好分摊**，不适合陌生人拼车、商业合租或任何需要“防逃单 / 防作弊 / 硬限额”的场景。

### 面板核心能力

- **四层解耦模型**：将 **使用人（User）**、**设备（Device）**、**Google 账号（Account）** 与 **主账号订阅池（Subscription Pool）** 彻底拆分，同一人跨 Mac / Linux 多机使用或临时切号不会互相串账；首页支持按「使用人」与「订阅池」双视角切换。
- **贴合节律的时间窗口与本机余量**：支持 `5h`（按近 5 个整点小时统计）、今天、本周、7 天、30 天、本月、全部多时间范围；客户端可选同步本机 Antigravity 的实时模型剩余比例与重置倒计时，方便车友判断是否接近限频窗口。
- **按池 AA 分摊、防乱序入账与历史防掉数**：支持按订阅池独立配置月费、币种与警戒线，提供按量 / 加权（`1 : 4 : 0.1`）等分摊参考；历史日桶服务端保留峰值快照并启用防乱序单调入账，避免某台电脑清理本地日志或迟到快照覆盖导致统计回落。
- **自定义预算与本机拦截（可选）**：管理员可在「本机拦截」中按设备 / 使用人 / 账号 / 订阅池 / 使用人×订阅池配置 `5h`（近 5 个整点小时）/ 今日 / 本周 / 本月 预算规则（支持总 Token 或加权消耗），面板统一评估并下发策略，首页展示成员护栏状态，配合客户端全局 Hook 在普通会话超额时自动拦停。
- **极轻量部署 & 一键接入**：后端 FastAPI + SQLite（WAL）单进程托管前端静态资源，2C2G 小鸡常驻约 35–50 MB，无需 Redis/MySQL；面板支持生成 `agy-sync://` 一键导入链接与 CLI 命令，macOS / Linux 复制即可接入。

完整架构、本地开发与生产部署步骤请见 [Panel/README.md](Panel/README.md)。

---

## 数据来源与统计口径

| 来源 | 用量日志 | 会话元数据（只读） |
| --- | --- | --- |
| App | `~/.gemini/antigravity/brain/<session>/.system_generated/logs/transcript_full.jsonl` | `~/.gemini/antigravity/conversation_summaries.db` |
| CLI | `~/.gemini/antigravity-cli` 下的 `transcript_full.jsonl` | `~/.gemini/antigravity-cli/conversation_summaries.db` |

- **总 Token** = 输入 + 输出 + 缓存读取；**缓存占输入** = 缓存读取 ÷（输入 + 缓存读取），分母为零时显示「—」。
- 只统计以换行结束且含 Token 字段的 `PLANNER_RESPONSE`（每轮响应计 1 次模型调用，并累加其 `tool_calls` 数量）；同时统计 `USER_INPUT` 作为用户提问次数。
- Antigravity 在单轮模型响应彻底结束并落盘后才写入 `transcript_full.jsonl`，因此长耗时思考/输出中的调用会在该轮完成后出现；未写入 `transcript_full.jsonl` 的内部辅助调用无法统计。
- App 与 CLI 的同名会话独立计数；日志被 Antigravity 清理后，对应用量会从报表移除。
- 面板与本机拦截规则中的 `5h` 窗口按**近 5 个整点小时**统计。
- 本机拦截默认不写入任何配置；仅在用户主动开启后写入 `~/.gemini/config/hooks.json` 与 `~/.gemini/antigravity-usage/`（`guard_config.json`、`policy.json`、`runtime_state.json`），卸载时仅移除本工具条目并保留其他 Hook。

---

## 开发测试

```sh
# macOS 单元测试
xcodebuild -project AntigravityUsageBar.xcodeproj -scheme AntigravityUsageBar \
  -destination 'platform=macOS' test

# Linux 单元测试
python3 -B -m unittest discover -s Linux -v

# 拼车面板后端测试
cd Panel/backend && .venv/bin/pytest -v

# 拼车面板前端类型检查、单测与构建
cd Panel/frontend && npm run typecheck && npm run test && npm run build
```

## 许可证

采用 [MIT 许可证](LICENSE)。
