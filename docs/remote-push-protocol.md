# 远程用量推送协议规范（Schema v1）

本文档定义了 **Antigravity Usage Bar**（macOS 菜单栏应用与 Linux `agy-usage` 后台服务/CLI）向外部接收服务推送本机 Token 用量、账号与机器信息的统一契约。

该协议面向「家庭组 / 团队多设备用量看板」等独立服务端项目设计：服务端只需实现 **1 个 HTTP POST 接收接口**，即可接收来自 macOS 与 Linux 多台设备的定期上报并完成成员归属、趋势聚合与在线状态展示。

---

## 1. 传输与请求约定

| 项目 | 规范 |
| --- | --- |
| 方法 | `POST` |
| 地址 | 用户在客户端填写的完整 URL（例如 `https://usage.example.com/api/v1/ingest` 或 `http://192.168.1.10:8080/ingest`），客户端原样请求，不自动拼接路径 |
| 允许协议 | `https://` 与 `http://`（兼容局域网 / Tailscale / 自建内网部署；客户端走系统 TLS 校验） |
| 编码 | UTF-8 JSON（`Content-Type: application/json; charset=utf-8`） |
| 超时 | 单次请求 `10s` |
| 重定向 | **不跟随重定向**（收到 `3xx` 视为失败，防止 `Authorization` 头在跨站重定向中泄漏） |
| 无变化心跳 | 即使距离上次推送没有新增 Token，定时任务仍会照常发送最新快照，兼作设备在线心跳 |

### 请求头（Headers）

```http
POST /api/v1/usage/push HTTP/1.1
Content-Type: application/json; charset=utf-8
Accept: application/json
User-Agent: AntigravityUsageBar/1.0.0 (macos)
X-Usage-Schema-Version: 1
X-Device-Id: 7f3c8e20-6a9c-4f2d-9b2a-2f0f1a8c4e12
Authorization: Bearer <optional-token>
```

- `X-Usage-Schema-Version`：当前固定为 `"1"`，便于服务端版本协商。
- `X-Device-Id`：与请求体中的 `device.device_id` 相同，便于网关层做日志追踪或限流。
- `Authorization`：**可选**。仅当客户端配置了非空 Token 时发送 `Bearer <token>`；留空时不发送该请求头。

---

## 2. 服务端响应与客户端重试约定

| HTTP 状态码 | 客户端判定 | 客户端行为 |
| --- | --- | --- |
| `200`–`299`（如 `200 OK` / `202 Accepted` / `204 No Content`） | **成功** | 记录最近成功时间，重置连续失败计数与退避周期；若响应 JSON 中携带 `policy` 对象（见第 8 节），客户端原子落盘到本地策略缓存并按需调整同步周期 |
| `401` / `403` | **鉴权失败** | 在状态中明确标记鉴权错误，进入指数退避 |
| `3xx` | **失败（拒绝重定向）** | 提示检查服务器地址是否为最终 URL，进入指数退避 |
| `4xx` / `5xx` / 网络超时 | **失败** | 记录状态码与服务端错误信息，进入指数退避 |

- **错误详情透传**：当服务端返回非 `2xx` 时，建议返回类似 `{"error": "invalid token"}`、`{"message": "..."}` 或 FastAPI 标准的 `{"detail": "..."}`（含 422 校验错误时的 `detail` 数组）的简短 JSON（或纯文本）。客户端会读取前 16 KB，优先提取 `error` / `message` / `detail` 字段（截断至 200 字符）展示在 macOS 设置页或 `agy-usage sync status` 中。
- **失败退避策略**：设用户配置的周期为 `I` 分钟（可选 `1 / 5 / 15 / 30 / 60`，默认 `5`）。连续失败第 `k` 次（`k >= 1`）后，下次调度间隔为 `min(I * 2^k, 60)` 分钟。用户手动点击「立即推送」或修改配置后立即清零退避计数。

---

## 3. 请求体（Payload）完整字段定义

所有时间戳均为带时区偏移的 ISO-8601 字符串，日历边界与本机面板一致，统一按 **`Asia/Shanghai` (`+08:00`)** 切分。所有 Token 与调用计数均为非负整数（JSON integer）。

### 3.1 顶层结构

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `schema_version` | `integer` | 是 | 协议版本号，当前固定为 `1` |
| `event_id` | `string` (UUID) | 是 | 本次推送的唯一标识，用于日志追踪与请求去重 |
| `trigger` | `string` | 是 | 触发原因：`"startup"`（启动首推）、`"scheduled"`（定时周期）、`"manual"`（手动立即推送）、`"test"`（测试连接） |
| `sent_at` | `string` (ISO-8601) | 是 | 客户端发出请求的时间（`+08:00`） |
| `timezone` | `string` | 是 | 统计日历时区，当前固定为 `"Asia/Shanghai"` |
| `device` | `object` | 是 | 机器与客户端元信息 |
| `member` | `object` | 是 | 成员与本机 Antigravity 账号信息 |
| `usage` | `object` | 是 | Token 用量汇总与时间桶明细（不包含具体任务标题与对话内容） |

### 3.2 `device`（机器信息）

不采集 IP 地址、MAC 地址、磁盘序列号或系统登录用户名。

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `device_id` | `string` (UUID) | 是 | 客户端首次生成并持久化的唯一设备 ID（**服务端设备主键**） |
| `label` | `string \| null` | 是 | 用户自定义设备备注名（如 `"家里 MacBook Pro"`），未填为 `null` |
| `hostname` | `string` | 是 | 系统主机名（macOS 优先本地化主机名/系统名，Linux 为 `socket.gethostname()`） |
| `platform` | `string` | 是 | `"macos"` 或 `"linux"` |
| `os_version` | `string` | 是 | 操作系统版本描述（如 `"macOS 15.4"`、`"Ubuntu 24.04.1 LTS"`） |
| `arch` | `string` | 是 | CPU 架构（如 `"arm64"`、`"x86_64"`） |
| `client_kind` | `string` | 是 | `"macos-app"` 或 `"linux-cli"` |
| `client_version` | `string` | 是 | 客户端版本号（如 `"1.0.0"`） |

### 3.3 `member`（成员与账号信息）

> **说明**：Antigravity 的本机账号需在 Antigravity daemon 运行时通过本机回环读取。当 Antigravity 暂时未运行时，客户端会自动回退到最近一次成功读取并本地缓存的账号，并通过 `account_source` 显式告知服务端。即使本机从未观测到账号，客户端仍会照常推送。

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `display_name` | `string \| null` | 是 | 用户可选填的家庭组成员显示名（如 `"小明"`），未填为 `null` |
| `primary_account` | `Account \| null` | 是 | 当前主账号（`accounts` 首项），无可用账号时为 `null` |
| `accounts` | `Account[]` | 是 | 本机探测到（或缓存）的所有去重账号列表，按 `(name, email)` 排序 |
| `account_source` | `string` | 是 | 账号数据来源：`"live"`（实时读取）、`"cached"`（本地最近缓存兜底）、`"none"`（暂无账号） |
| `account_observed_at` | `string \| null` | 是 | 最近一次实时成功读到账号的 ISO-8601 时间；若 `account_source` 为 `"none"` 则为 `null` |

`Account` 对象结构：

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `name` | `string` | 是 | Antigravity 显示名 |
| `email` | `string` | 是 | Antigravity 登录邮箱（服务端按小写归一化登记到独立 `accounts` 表） |
| `tier_id` | `string` | 否 | 本机 `GetUserStatus` 可选探测到的套餐 ID（如 `"g1-ultra-tier"`），读不到时省略 |
| `tier_name` | `string` | 否 | 本机 `GetUserStatus` 可选探测到的套餐名称（如 `"Google AI Ultra"`），读不到时省略 |
| `quota` | `AccountQuotaSnapshot` | 否 | 仅当 `account_source` 为 `"live"` 且本机 `GetUserStatus` 返回有效配额信息时附带（不写入客户端本地磁盘缓存） |

`AccountQuotaSnapshot` 对象结构（可选）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `observed_at` | `string` (ISO-8601) | 本机实时观测配额快照的时间（`+08:00`） |
| `source` | `string` | 固定为 `"live"` |
| `buckets` | `QuotaBucket[]` | 各模型池余量条目：`{ bucket_id, label, window ("5h" \| "weekly" \| "daily" \| "model"), remaining_fraction (0.0~1.0), reset_time (ISO-8601 \| null) }` |

### 3.4 `usage`（用量数据）

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `generated_at` | `string` (ISO-8601) | 是 | 本机快照统计基准时间（`+08:00`） |
| `file_count` | `integer` | 是 | 本机扫描到的 `transcript_full.jsonl` 日志文件数 |
| `read_failures` | `integer` | 是 | 本次扫描中读取失败的文件/目录数（正常为 `0`） |
| `summary` | `object` | 是 | 四个常用时间窗口的聚合快照：`today`、`7d`、`30d`、`all` |
| `buckets` | `object` | 是 | 按小时与按天拆分的时间桶聚合明细，用于趋势图与历史持久留存 |

#### `summary.<range>`（`today` / `7d` / `30d` / `all`）

每个窗口包含：

- `overall`：`OverallMetrics`
- `models`：`ModelMetrics[]`（按 `total_tokens` 降序，再按名称升序）
- `sources`：`SourceMetrics[]`（`"App"` / `"CLI"`，按 `total_tokens` 降序）

指标字段定义：

| 字段 | 类型 | 出现位置 | 说明 |
| --- | --- | --- | --- |
| `input_tokens` | `integer` | `overall` / `models` / `sources` / `buckets` | 非缓存输入 Token |
| `output_tokens` | `integer` | `overall` / `models` / `sources` / `buckets` | 输出 Token |
| `cache_read_tokens` | `integer` | `overall` / `models` / `sources` / `buckets` | 缓存读取 Token |
| `total_tokens` | `integer` | `overall` / `models` / `sources` / `buckets` | `input_tokens + output_tokens + cache_read_tokens` |
| `cache_share` | `number \| null` | `overall` / `models` / `sources` / `buckets` | `cache_read_tokens / (input_tokens + cache_read_tokens)`，分母为 `0` 时为 `null` |
| `responses` | `integer` | `overall` / `models` / `sources` / `buckets` | 模型响应轮次（`PLANNER_RESPONSE` 条数） |
| `tool_calls` | `integer` | `overall` / `models` / `sources` / `buckets` | 工具调用总次数 |
| `user_prompts` | `integer` | `overall` / `sources` / `*_prompts` | 用户提问次数（`USER_INPUT` 条数；日志中提问不绑定具体模型，因此不放在 `models` 维度） |
| `model` | `string \| null` | `models` / `hourly` / `daily` | 日志原始模型 ID（可能为 `null`） |
| `display_name` | `string` | `models` / `hourly` / `daily` | 客户端生成的人类可读模型名（如 `"Gemini 2.5 Pro"`、`"Claude Opus 4.5 (thinking)"`、`null` 时为 `"未知模型"`） |
| `source` | `string` | `sources` / `hourly` / `daily` / `*_prompts` | 固定为 `"App"` 或 `"CLI"` |

#### `buckets`（时间桶明细）

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `hourly_window_hours` | `integer` | 固定为 `48`：包含当前小时及之前 47 小时（按 `Asia/Shanghai` 整点对齐，覆盖今天与昨天） |
| `daily_window_days` | `integer` | 固定为 `90`：包含今天及之前 89 个自然日（按 `Asia/Shanghai` 零点对齐） |
| `hourly` | `HourlyBucket[]` | 仅包含非空桶，按 `(bucket_start, source, model)` 升序；`bucket_start` 形如 `"2026-11-28T17:00:00+08:00"` |
| `daily` | `DailyBucket[]` | 仅包含非空桶，按 `(date, source, model)` 升序；`date` 形如 `"2026-11-28"` |
| `hourly_prompts` | `HourlyPromptBucket[]` | 48 小时内按 `(bucket_start, source)` 聚合的 `user_prompts`（仅含 `user_prompts > 0`） |
| `daily_prompts` | `DailyPromptBucket[]` | 90 天内按 `(date, source)` 聚合的 `user_prompts`（仅含 `user_prompts > 0`） |

---

## 4. 完整示例 Payload

```json
{
  "schema_version": 1,
  "event_id": "550e8400-e29b-41d4-a716-446655440000",
  "trigger": "scheduled",
  "sent_at": "2026-11-28T17:45:00+08:00",
  "timezone": "Asia/Shanghai",
  "device": {
    "device_id": "7f3c8e20-6a9c-4f2d-9b2a-2f0f1a8c4e12",
    "label": "家里 MacBook Pro",
    "hostname": "MacBook-Pro.local",
    "platform": "macos",
    "os_version": "macOS 15.4",
    "arch": "arm64",
    "client_kind": "macos-app",
    "client_version": "1.0.0"
  },
  "member": {
    "display_name": "小明",
    "primary_account": {
      "name": "Xiao Ming",
      "email": "xiaoming@example.com"
    },
    "accounts": [
      {
        "name": "Xiao Ming",
        "email": "xiaoming@example.com"
      }
    ],
    "account_source": "live",
    "account_observed_at": "2026-11-28T17:44:50+08:00"
  },
  "usage": {
    "generated_at": "2026-11-28T17:45:00+08:00",
    "file_count": 12,
    "read_failures": 0,
    "summary": {
      "today": {
        "overall": {
          "input_tokens": 12000,
          "output_tokens": 3500,
          "cache_read_tokens": 84000,
          "total_tokens": 99500,
          "cache_share": 0.875,
          "responses": 18,
          "tool_calls": 42,
          "user_prompts": 6
        },
        "models": [
          {
            "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
            "display_name": "Gemini 2.5 Pro",
            "input_tokens": 12000,
            "output_tokens": 3500,
            "cache_read_tokens": 84000,
            "total_tokens": 99500,
            "cache_share": 0.875,
            "responses": 18,
            "tool_calls": 42
          }
        ],
        "sources": [
          {
            "source": "App",
            "input_tokens": 10000,
            "output_tokens": 3000,
            "cache_read_tokens": 70000,
            "total_tokens": 83000,
            "cache_share": 0.875,
            "responses": 15,
            "tool_calls": 35,
            "user_prompts": 5
          },
          {
            "source": "CLI",
            "input_tokens": 2000,
            "output_tokens": 500,
            "cache_read_tokens": 14000,
            "total_tokens": 16500,
            "cache_share": 0.875,
            "responses": 3,
            "tool_calls": 7,
            "user_prompts": 1
          }
        ]
      },
      "7d": {
        "overall": {
          "input_tokens": 12000,
          "output_tokens": 3500,
          "cache_read_tokens": 84000,
          "total_tokens": 99500,
          "cache_share": 0.875,
          "responses": 18,
          "tool_calls": 42,
          "user_prompts": 6
        },
        "models": [
          {
            "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
            "display_name": "Gemini 2.5 Pro",
            "input_tokens": 12000,
            "output_tokens": 3500,
            "cache_read_tokens": 84000,
            "total_tokens": 99500,
            "cache_share": 0.875,
            "responses": 18,
            "tool_calls": 42
          }
        ],
        "sources": [
          {
            "source": "App",
            "input_tokens": 10000,
            "output_tokens": 3000,
            "cache_read_tokens": 70000,
            "total_tokens": 83000,
            "cache_share": 0.875,
            "responses": 15,
            "tool_calls": 35,
            "user_prompts": 5
          },
          {
            "source": "CLI",
            "input_tokens": 2000,
            "output_tokens": 500,
            "cache_read_tokens": 14000,
            "total_tokens": 16500,
            "cache_share": 0.875,
            "responses": 3,
            "tool_calls": 7,
            "user_prompts": 1
          }
        ]
      },
      "30d": {
        "overall": {
          "input_tokens": 12000,
          "output_tokens": 3500,
          "cache_read_tokens": 84000,
          "total_tokens": 99500,
          "cache_share": 0.875,
          "responses": 18,
          "tool_calls": 42,
          "user_prompts": 6
        },
        "models": [
          {
            "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
            "display_name": "Gemini 2.5 Pro",
            "input_tokens": 12000,
            "output_tokens": 3500,
            "cache_read_tokens": 84000,
            "total_tokens": 99500,
            "cache_share": 0.875,
            "responses": 18,
            "tool_calls": 42
          }
        ],
        "sources": [
          {
            "source": "App",
            "input_tokens": 10000,
            "output_tokens": 3000,
            "cache_read_tokens": 70000,
            "total_tokens": 83000,
            "cache_share": 0.875,
            "responses": 15,
            "tool_calls": 35,
            "user_prompts": 5
          },
          {
            "source": "CLI",
            "input_tokens": 2000,
            "output_tokens": 500,
            "cache_read_tokens": 14000,
            "total_tokens": 16500,
            "cache_share": 0.875,
            "responses": 3,
            "tool_calls": 7,
            "user_prompts": 1
          }
        ]
      },
      "all": {
        "overall": {
          "input_tokens": 12000,
          "output_tokens": 3500,
          "cache_read_tokens": 84000,
          "total_tokens": 99500,
          "cache_share": 0.875,
          "responses": 18,
          "tool_calls": 42,
          "user_prompts": 6
        },
        "models": [
          {
            "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
            "display_name": "Gemini 2.5 Pro",
            "input_tokens": 12000,
            "output_tokens": 3500,
            "cache_read_tokens": 84000,
            "total_tokens": 99500,
            "cache_share": 0.875,
            "responses": 18,
            "tool_calls": 42
          }
        ],
        "sources": [
          {
            "source": "App",
            "input_tokens": 10000,
            "output_tokens": 3000,
            "cache_read_tokens": 70000,
            "total_tokens": 83000,
            "cache_share": 0.875,
            "responses": 15,
            "tool_calls": 35,
            "user_prompts": 5
          },
          {
            "source": "CLI",
            "input_tokens": 2000,
            "output_tokens": 500,
            "cache_read_tokens": 14000,
            "total_tokens": 16500,
            "cache_share": 0.875,
            "responses": 3,
            "tool_calls": 7,
            "user_prompts": 1
          }
        ]
      }
    },
    "buckets": {
      "hourly_window_hours": 48,
      "daily_window_days": 90,
      "hourly": [
        {
          "bucket_start": "2026-11-28T17:00:00+08:00",
          "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
          "display_name": "Gemini 2.5 Pro",
          "source": "App",
          "input_tokens": 10000,
          "output_tokens": 3000,
          "cache_read_tokens": 70000,
          "total_tokens": 83000,
          "cache_share": 0.875,
          "responses": 15,
          "tool_calls": 35
        },
        {
          "bucket_start": "2026-11-28T17:00:00+08:00",
          "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
          "display_name": "Gemini 2.5 Pro",
          "source": "CLI",
          "input_tokens": 2000,
          "output_tokens": 500,
          "cache_read_tokens": 14000,
          "total_tokens": 16500,
          "cache_share": 0.875,
          "responses": 3,
          "tool_calls": 7
        }
      ],
      "daily": [
        {
          "date": "2026-11-28",
          "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
          "display_name": "Gemini 2.5 Pro",
          "source": "App",
          "input_tokens": 10000,
          "output_tokens": 3000,
          "cache_read_tokens": 70000,
          "total_tokens": 83000,
          "cache_share": 0.875,
          "responses": 15,
          "tool_calls": 35
        },
        {
          "date": "2026-11-28",
          "model": "MODEL_GOOGLE_GEMINI_2_5_PRO",
          "display_name": "Gemini 2.5 Pro",
          "source": "CLI",
          "input_tokens": 2000,
          "output_tokens": 500,
          "cache_read_tokens": 14000,
          "total_tokens": 16500,
          "cache_share": 0.875,
          "responses": 3,
          "tool_calls": 7
        }
      ],
      "hourly_prompts": [
        {
          "bucket_start": "2026-11-28T17:00:00+08:00",
          "source": "App",
          "user_prompts": 5
        },
        {
          "bucket_start": "2026-11-28T17:00:00+08:00",
          "source": "CLI",
          "user_prompts": 1
        }
      ],
      "daily_prompts": [
        {
          "date": "2026-11-28",
          "source": "App",
          "user_prompts": 5
        },
        {
          "date": "2026-11-28",
          "source": "CLI",
          "user_prompts": 1
        }
      ]
    }
  }
}
```

---

## 5. 服务端建模与幂等聚合建议

为方便家庭组看板服务端快速落地，推荐采用以下落库与聚合策略：

1. **设备主表（`devices`）**：
   - 主键：`device_id`。
   - 每次收到推送即 `UPSERT`：`label`、`hostname`、`platform`、`os_version`、`arch`、`client_kind`、`client_version`、`member_display_name`、`account_email`（小写归一化）、`account_name`、`account_source`、`account_observed_at`、`last_seen_at = sent_at`、`last_summary_json = usage.summary`。
   - **成员归属建议**：优先以 `lower(member.primary_account.email)` 归并同一成员名下的多台设备（如一台 Mac + 两台 Linux 开发机）；若 `primary_account` 为 `null`，则暂用 `member.display_name` 或 `device_id` 作为临时展示分组，待后续设备观测到邮箱后自动归并。
   - **在线状态判定**：`now - last_seen_at <= max(15min, 2 * expected_interval)` 视为在线。

2. **按小时 / 按天事实表（`usage_hourly` / `usage_daily`）**：
   - 唯一键：
     - `usage_hourly`: `(device_id, bucket_start, source, model_key)`
     - `usage_daily`: `(device_id, date, source, model_key)`
     - （注意：`model` 字段可能为 `null`，入库主键建议归一化为 `model_key = model ?? ""`。）
   - 写入策略：**幂等覆盖（`ON CONFLICT DO UPDATE`）**。
     - 因为本机日志可能随时间被 Antigravity 清理，若希望保留已被本地清理的历史峰值，也可以对**早于昨天**的历史桶采用 `GREATEST(existing, incoming)` 或仅覆盖最近几天的数据；对今天/最近 48 小时直接用最新值覆盖。
   - 提问数同理，使用唯一键 `(device_id, bucket_start, source)` / `(device_id, date, source)` 做 `UPSERT`。

3. **家庭组看板查询**：
   - **全组今日 / 近 7 天 / 近 30 天 / 任意日期排行**：直接对 `usage_daily`（今日小时图查 `usage_hourly`）按 `account_email`（或成员表）做 `SUM(input_tokens)`、`SUM(output_tokens)`、`SUM(cache_read_tokens)`、`SUM(total_tokens)`、`SUM(responses)`、`SUM(tool_calls)` 即可，天然支持单人多机合并且无重复计数。
   - **单设备即时总览**：可直接读 `devices.last_summary_json`，零聚合延迟。
   - **鉴权校验**：若启用 Token，校验 `Authorization: Bearer <token>` 与服务端预设家庭组密钥（使用常量时间比较）即可；也可为每位成员发放不同 Token 并在服务端记录归属。

---

## 6. 调试技巧

- **macOS**：在菜单栏面板点击「设置 → 远程推送」，点击「Payload 示例」即可把当前本机真实生成的完整 JSON 复制到剪贴板，用于模拟 `curl -X POST` 调试服务端。
- **Linux**：运行 `agy-usage sync push --dry-run` 可在不发起网络请求的情况下直接输出完整 JSON Payload。

---

## 7. 一键导入链接格式（`agy-sync://v1`）

为了方便拼车面板或队友快速把推送配置分发给 macOS 与 Linux 客户端，双端统一支持 `agy-sync://v1` 导入链接、JSON 对象或 `agy-usage sync config ...` 命令粘贴导入（导入时严格保留本机已有 `device_id` 与账号缓存，不发生设备主键冲突）：

```text
agy-sync://v1?url=https%3A%2F%2Fpanel.example.com%2Fapi%2Fv1%2Fusage%2Fpush&token=agy_xxx&interval=5&enable=1&name=Antigravity%20%E6%8B%BC%E8%BD%A6%E7%9C%8B%E6%9D%BF
```

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `url`（或 `endpoint_url`） | 是 | 完整接收 URL（`https://` 或 `http://`） |
| `token` | 否 | 可选 Bearer Token；留空或不传表示无 Token（不会继承旧服务的 Token） |
| `interval`（或 `interval_minutes`） | 否 | 推送周期（`1`–`1440` 分钟，省略则保留本机当前周期） |
| `enable`（或 `enabled`） | 否 | `1/true` 或 `0/false`，省略默认 `1`（导入即开启） |
| `member`（或 `member_display_name`） | 否 | 可选成员显示名；省略时保留本机已有备注 |
| `device`（或 `device_label`） | 否 | 可选设备备注；省略时保留本机已有设备备注 |
| `name` | 否 | 面板名称，仅用于客户端确认提示展示 |

- **macOS**：支持在「设置 → 远程推送」点 **「一键导入」**（自动识别剪贴板或展开粘贴框），也支持通过浏览器点击 `agy-sync://v1?...` 直接唤起面板并在用户确认后导入推送。
- **Linux CLI**：支持 `agy-usage sync import '<agy-sync://v1?...>' --push`（同样支持 `--file <path>` 或标准输入管道）以及 `agy-usage sync export` 导出当前配置链接。

---

## 8. 预算策略响应与主动检查（`policy` & `GET /api/v1/quota/check`）

为支持客户端全局 Hook 本机熔断（仅覆盖普通会话），服务端在保持请求体 Schema v1 向后兼容的前提下，于 `POST /api/v1/usage/push` 的 `200 OK` 响应体中新增可选字段，并提供轻量查询接口：

### 8.1 `POST /api/v1/usage/push` 响应扩展

```json
{
  "ok": true,
  "event_id": "550e8400-e29b-41d4-a716-446655440000",
  "device_id": "7f3c8e20-6a9c-4f2d-9b2a-2f0f1a8c4e12",
  "user_id": 2,
  "member_id": 2,
  "account_id": 1,
  "duplicate": false,
  "stale": false,
  "hourly_upserted": 4,
  "daily_upserted": 2,
  "policy": {
    "policy_schema_version": 1,
    "policy_id": "9f2a1d3b4c5e6f70",
    "device_id": "7f3c8e20-6a9c-4f2d-9b2a-2f0f1a8c4e12",
    "guard_enabled": true,
    "allowed": false,
    "decision": "block",
    "fail_mode": "open",
    "scope_note": "自定义预算本机拦截（仅覆盖普通会话）",
    "highest_ratio": 1.042,
    "suggested_sync_interval_seconds": 60,
    "issued_at": "2026-12-06T10:15:00+08:00",
    "expires_at": "2026-12-06T10:25:00+08:00",
    "ttl_seconds": 600,
    "user_message": "已达到拼车预算「MacBook 本周预算」（本周）上限：52.10M / 50.00M Tokens，已自动暂停本机普通会话调用。",
    "matched_rule": {
      "id": 3,
      "name": "MacBook 本周预算",
      "scope_type": "device",
      "device_id": "7f3c8e20-6a9c-4f2d-9b2a-2f0f1a8c4e12",
      "user_id": null,
      "account_id": null,
      "pool_id": null,
      "window_kind": "week",
      "window_label": "本周",
      "metric": "total_tokens",
      "metric_label": "总 Tokens",
      "action": "block",
      "warn_ratio": 0.8,
      "used": 52100000,
      "limit": 50000000,
      "ratio": 1.042,
      "status": "exceeded",
      "reset_at": "2026-12-07T00:00:00+08:00"
    },
    "evaluations": []
  }
}
```

#### `policy` 字段说明

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `policy_schema_version` | `integer` | 策略格式版本号，当前为 `1` |
| `policy_id` | `string` | 基于设备上下文与当前评估结果生成的 16 位十六进制指纹 |
| `device_id` | `string` | 策略对应的目标设备 ID |
| `guard_enabled` | `boolean` | 服务端全局本机拦截开关状态 |
| `allowed` | `boolean` | 本次评估是否允许继续普通会话（`guard_enabled=false` 时恒为 `true`） |
| `decision` | `string` | `"allow"` \| `"warn"` \| `"block"` \| `"disabled"` |
| `fail_mode` | `string` | 客户端缓存缺失或过期时的兜底策略：`"open"`（放行）或 `"closed"`（拦截） |
| `scope_note` | `string` | 作用域说明（仅覆盖普通会话） |
| `highest_ratio` | `number` | 命中的所有启用规则中的最高消耗比例（保留 4 位小数） |
| `suggested_sync_interval_seconds` | `integer \| null` | 临近或超过阈值时建议客户端临时提频的同步间隔（秒）；无需提频或全局停用时为 `null` |
| `issued_at` | `string` (ISO-8601) | 策略签发时间 |
| `expires_at` | `string` (ISO-8601) | 策略过期时间（`issued_at + ttl_seconds`） |
| `ttl_seconds` | `integer` | 策略缓存有效期（秒，默认 `600`） |
| `user_message` | `string \| null` | 触发预警或拦截时展示给终端用户的中文提示（`5h` 窗口显示 `预计 HH:MM 窗口滚动`） |
| `matched_rule` | `object \| null` | 优先级最高的命中规则详情（结构与 `evaluations` 元素一致） |
| `evaluations` | `array<object>` | 当前设备命中的所有已启用规则的评估明细列表 |

- `stale`：当客户端乱序上报了 `usage.generated_at` 早于服务端已应用快照的旧数据时为 `true`；服务端保留已有高水位账目（仅记审计日志 `stale_ignored`），仍返回 `200 OK` 与最新 `policy`。
- `policy`：旧版客户端可安全忽略；新版客户端在 `200`–`299` 时原子落盘至 `~/.gemini/antigravity-usage/quota-policy.json`，若 `suggested_sync_interval_seconds` 非空且低于当前周期则自动临时提频；仅当 `policy` 尚未过期且大于 0 时提频生效，服务端返回成功响应但未携带 `policy` 时客户端会重置临时提频。

### 8.2 `GET /api/v1/quota/check`

- **用途**：客户端手动刷新或切号后主动拉取最新 `policy`，无需重新全量扫描日志推送。
- **URL 推导规则**：客户端基于已配置的 `push_url` 去除末尾 `/` 后推导检查端点：
  - 若 `push_url` 以 `/api/v1/usage/push` 结尾，替换该后缀为 `/api/v1/quota/check`（保留反向代理路径前缀，如 `https://host/proxy/api/v1/usage/push` → `https://host/proxy/api/v1/quota/check`）；
  - 若 `push_url` 路径中包含 `/api/v1/` 或等于 `/api/v1`，保留其 `/api/v1` 前缀并拼接 `/quota/check`；
  - 其他自定义根路径则回退为 `<origin>/api/v1/quota/check`，并附加 `?device_id=<url_encoded_device_id>`。
- **参数**：Query `device_id=<uuid>`（或请求头 `X-Device-Id: <uuid>`）；两者均未提供时返回 `400 Bad Request`。
- **鉴权与越权隔离**：复用 `Authorization: Bearer <token>`（缺少或无效 Token 返回 `401 Unauthorized`）。
  - 若使用绑定特定使用人的 Token（`bound_user_id` 非空）：仅允许查询归属该使用人的设备；**无论目标设备归属他人还是不存在，统一返回 `403 Forbidden`**（避免暴露设备是否存在）。
  - 若使用全组通用 Token（`bound_user_id` 为空）：可查询任意已建档设备；设备不存在时返回 `404 Not Found`。
- **响应**：`{"ok": true, "policy": { ... }}`。

---

## 9. 本期周期汇总（GET /api/v1/cycle/summary）

macOS App 可使用该接口拉取当前设备所属拼车池的「本期」用量。周期优先使用服务端观测到的 weekly 配额桶，缺少有效桶时使用上海时区自然周一 00:00 作为起点。接口只返回汇总与成员显示名，不返回邮箱、账号标识或其他设备明细。

### 9.1 请求

```http
GET /api/v1/cycle/summary?device_id=7f3c8e20-6a9c-4f2d-9b2a-2f0f1a8c4e12 HTTP/1.1
Authorization: Bearer <token>
X-Device-Id: 7f3c8e20-6a9c-4f2d-9b2a-2f0f1a8c4e12
```

`device_id` 可放在 Query 或 `X-Device-Id` 请求头中。两者均缺失时返回 `400`。接口沿用远程推送的 Bearer Token、IP 限流和个人 Token `last_used_at` 节流更新。

| 状态码 | 条件 |
| --- | --- |
| `200` | 返回本期周期汇总 |
| `400` | 缺少 `device_id` |
| `401` | 缺少或无效 Bearer Token |
| `403` | 个人 Token 查询他人设备或不存在设备 |
| `404` | 全组 Token 查询不存在设备 |
| `429` | 超出接口限流，响应带 `Retry-After` |

### 9.2 响应

```json
{
  "ok": true,
  "schema_version": 1,
  "generated_at": "2026-12-25T17:00:00+08:00",
  "timezone": "Asia/Shanghai",
  "group_name": "Antigravity 拼车看板",
  "device_id": "7f3c8e20-6a9c-4f2d-9b2a-2f0f1a8c4e12",
  "current_user_id": 2,
  "current_user_name": "小明",
  "default_pool_id": 1,
  "can_switch_pools": true,
  "pools": [
    {
      "pool_id": 1,
      "pool_name": "Ultra 主池",
      "pool_color": "indigo",
      "plan_type": "ultra",
      "is_current_device_pool": true,
      "has_weekly_quota": true,
      "cycle_source": "live_quota",
      "cycle_start": "2026-12-22T17:00:00+08:00",
      "cycle_end": "2026-12-25T17:00:00+08:00",
      "cycle_reset_at": "2026-12-29T17:00:00+08:00",
      "reset_in_seconds": 345600,
      "cycle_total_tokens": 1380000,
      "overall_used_fraction": 0.345,
      "overall_remaining_fraction": 0.655,
      "observed_at": "2026-12-25T16:59:00+08:00",
      "participant_count": 2,
      "buckets": [
        {
          "bucket_id": "gemini:weekly",
          "label": "Gemini Models",
          "family": "gemini",
          "remaining_fraction": 0.655,
          "used_fraction": 0.345,
          "reset_time": "2026-12-29T17:00:00+08:00",
          "is_expired": false,
          "reset_in_seconds": 345600,
          "cycle_start": "2026-12-22T17:00:00+08:00",
          "cycle_reset_at": "2026-12-29T17:00:00+08:00",
          "cycle_source": "live_quota",
          "cycle_tokens": 1380000,
          "cycle_api_cost_usd": 0.0,
          "estimated_full_week_tokens": 4000000,
          "estimated_full_week_api_cost_usd": 0.0,
          "low_confidence": false,
          "unattributed_used_fraction": 0.0,
          "segments": []
        }
      ],
      "participants": [
        {
          "user_id": 2,
          "user_name": "小明",
          "user_color": "indigo",
          "is_self": true,
          "cycle_tokens": 660000,
          "share_of_used": 0.478261,
          "share_of_weekly_quota": 0.165
        },
        {
          "user_id": 3,
          "user_name": "小红",
          "user_color": "emerald",
          "is_self": false,
          "cycle_tokens": 720000,
          "share_of_used": 0.521739,
          "share_of_weekly_quota": 0.18
        }
      ]
    }
  ],
  "fallback_group": null
}
```

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | `integer` | 当前为 `1` |
| `current_user_id` / `current_user_name` | `integer | null` / `string | null` | 当前设备归属的使用人。未分配时为空 |
| `default_pool_id` | `integer | null` | 当前设备有效账号所属池。全组 Token 用它作为首屏池 |
| `can_switch_pools` | `boolean` | `pools` 中可见池数量大于 1 时为 `true` |
| `cycle_source` | `string` | `"live_quota"` 或 `"calendar_week"` |
| `cycle_start` / `cycle_end` / `cycle_reset_at` | `string | null` | 周期起点、当前统计终点和预计重置时刻 |
| `cycle_total_tokens` | `integer` | 池内本期所有可见成员合计，等于 `participants[].cycle_tokens` 之和 |
| `overall_used_fraction` / `overall_remaining_fraction` | `number | null` | 有未过期周配额时提供。刚重置且尚无新快照时保持 `null` |
| `buckets` | `array<object>` | 周配额桶明细，包含 `family`、`remaining_fraction`、`used_fraction`、`cycle_start`、`cycle_reset_at`、`cycle_source` 等字段 |
| `participants` | `array<object>` | 池内成员排行，包含零用量但仍参与该池的成员 |
| `share_of_used` | `number` | `cycle_tokens / cycle_total_tokens`，本池成员合计为 `1`（无用量时为 `0`） |
| `share_of_weekly_quota` | `number | null` | `overall_used_fraction * share_of_used`，无有效周配额时为 `null` |
| `fallback_group` | `object | null` | 面板没有可见订阅池且使用全组 Token 时的全组成员汇总。个人 Token 不会通过该字段暴露其他成员。未分配设备用量会以 `user_id: null`、`user_name: "待分配设备"`、`user_color: "slate"` 的成员计入 |

绑定个人 Token 时，`pools` 仅包含该使用人参与的可见池。全组 Token 可返回多个可见池，客户端使用 `default_pool_id` 作为默认选择。所有周期账本按 `(pool_id, model_family)` 过滤，边界日对每台设备优先采用 hourly 桶，缺失时回退 daily 桶，避免跨重置日串账或重复计数。
