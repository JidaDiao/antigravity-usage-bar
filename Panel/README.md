# Antigravity 拼车面板（Carpool Usage Panel）

面向家庭组 / 拼车团队的自托管多设备 Token 用量看板，完整对接 [远程用量推送协议规范（Schema v1）](../docs/remote-push-protocol.md)。

## 核心特性

- **零额外中间件，极轻量常驻**：FastAPI + Uvicorn + SQLite（WAL 模式）统一托管静态前端，2C2G 服务器常驻内存约 35–50 MB，备份只需复制单个 `usage.db` 文件。
- **跨设备自动归人 & 历史保底**：优先按登录邮箱（小写归一化）自动将同一车友的 Mac 与 Linux 多台设备合并；早于昨天的历史日桶保留峰值原子快照，防止某台电脑清理本地日志后历史账单掉数。
- **拼车专属能力**：
  - 全组总览、交互式小时/按日/按周走势图（支持「按成员堆叠」与「入/出/缓构成」切换及悬停检视）。
  - 成员用量排行与占比、点击下钻查看名下每台设备在离线心跳与模型偏好。
  - 可选 **AA 月费分摊估算**（支持「按总 Token 占比」或「按加权消耗 1:4:0.1 占比」）与 **日/月用量警戒线**（80% 预警、100% 标红）。
  - 默认脱敏普通视角邮箱、支持一键复制 macOS 参数与 Linux `agy-usage sync config` 接入命令。
- **三层安全隔离**：设备上报 Bearer Token（支持全局 Token 轮换 + 成员专属 Token 独立吊销）、看板共享查看密码（HttpOnly 签名 Cookie）、车主管理员密码（改昵称/配色/合并成员/删旧设备/管密钥）。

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
2. 执行发布脚本（本地构建静态前端并上传部署到 `/opt/antigravity-panel`，首次部署自动生成强随机 `.env`）：
   ```sh
   chmod +x Panel/deploy/deploy.sh
   PANEL_SSH_TARGET=root@<server-ip> PANEL_DOMAIN=panel.example.com ./Panel/deploy/deploy.sh
   ```
3. 使用 Certbot 申请证书并参考 `Panel/deploy/nginx-panel.conf.example` 配置 Nginx 反代，完成后客户端直连 `https://<domain>/api/v1/usage/push` 即可（HTTPS 直连无 `3xx` 重定向）。
