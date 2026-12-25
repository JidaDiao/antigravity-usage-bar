# Antigravity 拼车面板（Carpool Usage Panel）

面向熟人朋友、家庭组与多设备自用的自托管 Token 用量看板，完整对接 [远程用量推送协议规范（Schema v1）](../docs/remote-push-protocol.md)。

## 设计初衷与信任边界

平时几个人合用一个或多个 Antigravity / Google AI 家庭组订阅时，大家分散在各自的 Mac / Linux 机器上工作，往往既不清楚当下 `5h` / 本周消耗到了什么位置，月底也不太好凭感觉讨论 AA 分摊。这个面板的初衷，是用尽量低的部署门槛，把小圈子里的聚合消耗直观地摊开来看，做到**透明看数、心里有底、友好协调**。

> [!IMPORTANT]
> **只能防君子，不能防小人——最好只和认识、彼此信任的人一起用。**
>
> - **上报机制决定信任前提**：面板本身不是 API 代理网关，所有 Token 用量都依赖各成员客户端读取本机 `transcript_full.jsonl` 日志后主动推送（可选的实时余量也是客户端本机采样）。
> - **无法防作弊或远端强管控**：面板服务端仍无法对照上游核验真实扣费，也无法从远端强行封禁某人的调用；任何成员都可以随时暂停推送、清空/修改本机日志、卸载本机 Hook、换用未上报设备或伪造上报请求。
> - **可选本机预算拦截（v1.4.0）**：支持通过客户端全局 `PreInvocation` Hook 在成员主动开启后提供本机超额提醒与普通会话拦截（不含子代理），与 Google 原生配额互相独立，仅作为防止“不知情超支”的熟人自律护栏。
> - **推荐场景**：熟人朋友、同事、家庭组之间基于互信的用量透明化、自觉限额与 AA 参考，或个人多台 Mac / Linux 机器的统一聚合统计。**不建议用于陌生人拼车、商业合租或需要防逃单/强制配额的场景。**

## 核心特性

- **零额外中间件，极轻量常驻**：FastAPI + Uvicorn + SQLite（WAL 模式）单进程同时托管静态前端，2C2G 服务器常驻内存约 35–50 MB，备份只需复制单个 `usage.db` 文件；旧版 v1 / v2 数据库升级启动时会自动无损迁移至最新 Schema（当前 v3）。
- **四层解耦数据模型**：将 **使用人（User）**、**设备（Device）**、**Google 账号（Account）** 与 **主账号订阅池（Subscription Pool）** 独立建模，支持独立号（`standalone`）与家庭组池并存；同一人名下多台设备或临时切号不会互相串账，首页支持在「按使用人」与「按订阅池」双视角间切换。
- **历史保底与防乱序入账**：早于昨天的历史日桶在服务端保留峰值快照，防止某台电脑清理本地日志后历史统计回落；同时服务端维护单调水位线，忽略迟到/旧快照乱序覆盖并钳制异常超前的客户端时钟。
- **拼车专属能力**：
  - **多窗口总览与走势**：面板默认打开「本期」，按实时周配额重置时间统计本期用量，并保留 `5h`（近 5 个整点小时）、今天、本周、7 天、30 天、本月、全部时间范围。交互式走势图支持按成员/订阅池堆叠、入/出/缓构成切换与悬停检视。
  - **本期占比口径**：排行榜、订阅池与成员详情主显示「占总用量」，有实时周配额时附带「占整周额度」。本期数据无实时额度时按上海时区自然周一 00:00 起算，多池重置时间不同会在总览中明确提示。
  - **可选本机实时余量快照**：兼容客户端可选上报的 Antigravity 模型剩余比例与重置时间（如 `5h` / `7d` 窗口），在订阅池与详情抽屉中辅助判断余量节奏。
  - **按池 AA 分摊与警戒线**：支持按订阅池分别配置月费、币种、限额，提供按总 Token 或加权消耗（`1 : 4 : 0.1`）分摊估算与日/月用量警戒线提醒。
  - **自定义预算与本机拦截策略**：管理员在「本机拦截」Tab 配置全局开关、策略 TTL、临近阈值提速同步，以及覆盖 `device / user / account / pool / user_pool` 五种作用域、`5h`（近 5 个整点小时）/ 今日 / 本周 / 本月窗口和总 Token / 加权消耗指标的预算规则；经 `POST /api/v1/usage/push` 响应与 `GET /api/v1/quota/check` 下发客户端，看板同步展示设备 Hook 状态与成员护栏卡（仅覆盖普通会话，与 Google 原生配额独立）。
  - **低摩擦接入与隐私保护**：默认脱敏普通视角邮箱；支持一键复制 `agy-sync://` 导入链接、macOS 参数与 Linux `agy-usage sync import` 接入命令。
- **三层安全隔离**：设备上报 Bearer Token（支持全局 Token 轮换 + 成员专属 Token 独立吊销）、看板共享查看密码（HttpOnly 签名 Cookie）、车主管理员密码（管理订阅池/账号归属/设备绑定/成员隐藏与恢复/密钥轮换；设备改绑默认仅影响后续数据，显式确认后才重算历史）。

## 本地开发与测试

```sh
# 1. 后端依赖与测试
python3 -m venv Panel/backend/.venv
Panel/backend/.venv/bin/pip install -r Panel/backend/requirements.txt pytest httpx
cd Panel/backend && .venv/bin/pytest -v

# 2. 启动本地后端（默认监听 127.0.0.1:9095）
cd Panel/backend && .venv/bin/uvicorn app.main:app --reload --port 9095

# 3. 前端检查、单测与开发/构建
cd Panel/frontend
npm install
npm run typecheck && npm run test && npm run build
npm run dev   # 本地热更新，/api 自动代理到 127.0.0.1:9095
```

## 生产部署（Ubuntu + systemd + Nginx + Certbot）

1. 将域名 DNS A 记录指向服务器 IP。
2. 执行发布脚本（默认本地构建静态前端并通过单次 SSH 会话流式上传部署到 `/opt/antigravity-panel`，避免触发 VPS `MaxStartups` 限制；首次部署自动生成强随机 `.env`）：
   ```sh
   chmod +x Panel/deploy/deploy.sh
   PANEL_SSH_TARGET=root@<server-ip> PANEL_DOMAIN=panel.example.com ./Panel/deploy/deploy.sh
   ```
   也支持将 `PANEL_SSH_TARGET`、`PANEL_DOMAIN`（以及可选 `PANEL_SSH_PASSWORD`、`PANEL_REMOTE_DIR`、`PANEL_SKIP_BUILD=1`）写在被 `.gitignore` 忽略的 `.env` 中（支持 `Panel/deploy/.env`、`Panel/.env` 或仓库根目录 `.env`），配置后直接运行 `./Panel/deploy/deploy.sh`。
   > 升级已有部署时，脚本会自动使用 Python SQLite 在线备份生成 `usage.db.bak-YYYYMMDD-HHMMSS`（`0600` 权限），并在重启 `antigravity-panel.service` 后自动校验本机 `/api/v1/health`。
3. 使用 Certbot 申请证书并参考 `Panel/deploy/nginx-panel.conf.example` 配置 Nginx 反代，完成后客户端直连 `https://<domain>/api/v1/usage/push` 即可（HTTPS 直连无 `3xx` 重定向）。
