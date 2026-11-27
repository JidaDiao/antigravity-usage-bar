<p align="center">
  <img src="docs/app-icon.png" width="120" height="120" alt="Antigravity Usage Bar 应用图标">
</p>

<h1 align="center">Antigravity Usage Bar</h1>

<p align="center">在 macOS 菜单栏查看本机 Antigravity App 和 CLI 的 Token 用量。</p>

<p align="center">
  <img src="docs/menu-bar-preview.png" width="360" alt="深色用量弹窗，包含 Token 汇总、小时用量图和模型明细">
</p>

<p align="center"><em>界面预览使用模拟数据。</em></p>

## 使用

启动后，点击菜单栏的仪表图标。用「今天」「7 天」「30 天」「全部」切换范围，再用「模型」或「来源」查看明细。底部的「登录时启动」开关由 macOS 管理。

- 时间范围使用 `Asia/Shanghai` 日历。今天按小时汇总，其余范围按天汇总。
- 总 Token 为输入、输出和缓存读取之和。缓存占输入为缓存读取 ÷（输入 + 缓存读取）。分母为零时显示「—」。
- 每 5 秒检查日志文件状态。只有文件变化时才重新读取，点击刷新按钮可以立即检查。

## 构建并安装

需要 **macOS 15 或更新版本**和 **Xcode 16 或更新版本**。使用 SwiftUI、Charts 和 ServiceManagement，无第三方依赖。

```sh
git clone https://github.com/JidaDiao/antigravity-usage-bar.git
cd antigravity-usage-bar

build_dir="$(mktemp -d "${TMPDIR:-/tmp}/antigravity-usage-bar.XXXXXX")"
xcodebuild -project AntigravityUsageBar.xcodeproj -scheme AntigravityUsageBar \
  -configuration Release -destination 'platform=macOS' \
  -derivedDataPath "$build_dir" build
```

首次安装时，把构建产物复制到用户的 Applications 目录并启动。

```sh
mkdir -p "$HOME/Applications"
app="$HOME/Applications/Antigravity Usage Bar.app"
test ! -e "$app" &&
  ditto --noextattr --norsrc "$build_dir/Build/Products/Release/Antigravity Usage Bar.app" "$app" &&
  open "$app"
```

也可用 Xcode 打开 `AntigravityUsageBar.xcodeproj`，选择 `AntigravityUsageBar` scheme 运行。用 **Product → Test** 可运行解析与聚合测试。

## 数据来源

| 来源 | 读取范围 |
| --- | --- |
| App | `~/.gemini/antigravity/brain/<session>/.system_generated/logs/transcript_full.jsonl` |
| CLI | `~/.gemini/antigravity-cli` 下的 `transcript_full.jsonl` |

只统计以换行结束且含 Token 字段的 `PLANNER_RESPONSE`。零 Token 响应仍计入响应次数，App 与 CLI 的同名会话各自计数，模型名保留日志原值。

用量来自这些本机响应记录。应用不访问网络、不监听端口，也不读取会话正文、数据库或凭据。它不修改 Antigravity 的文件。

## 许可证

采用 [MIT 许可证](LICENSE)。
