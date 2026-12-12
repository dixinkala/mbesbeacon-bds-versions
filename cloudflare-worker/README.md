# 外部每小时触发器（Cloudflare Worker）

GitHub Actions 的 `schedule` 在公开仓库可能被限流到约 4–6 小时一次。
这个 Worker 用 Cloudflare Cron 每小时调用 GitHub 的 `workflow_dispatch`，
确保 `update.yml` 真正每小时运行。

## 前置条件

- Cloudflare 免费账号
- 一个 **fine-grained PAT**，仅授予
  `dixinkala/mbesbeacon-bds-versions` 的 **Actions: write** 权限
- 本机可运行 Node.js / `npx`

## 部署

```bash
cd cloudflare-worker
npx wrangler deploy
npx wrangler secret put GITHUB_TOKEN
# 粘贴前面创建的 PAT
npx wrangler secret put MANUAL_TRIGGER_TOKEN
# 如需手动触发，设置一个随机令牌；不设置则 HTTP 入口返回 404
```

手动触发：

```bash
curl -X POST "https://mbes-manifest-cron.dexinkala.workers.dev/" \
  -H "X-Manual-Token: <MANUAL_TRIGGER_TOKEN>"
```

`wrangler.toml` 已配置：

- Cron：`7 * * * *`（每小时第 7 分钟，UTC）
- 目标：`dixinkala/mbesbeacon-bds-versions` 的 `update.yml`，ref `main`

部署后可在 Cloudflare Dashboard → Workers → `mbes-manifest-cron` →
Triggers 查看 Cron，或在 Logs 中查看每次 dispatch 结果。

## 验证

手动触发一次 Worker（Dashboard → Triggers → Cron → Run）后，在
`https://github.com/dixinkala/mbesbeacon-bds-versions/actions` 应看到一条
`workflow_dispatch` 运行记录。

## 安全

- `GITHUB_TOKEN` 只作为 Worker Secret 保存，不写入仓库。
- PAT 使用 **fine-grained token**，只选 `dixinkala/mbesbeacon-bds-versions`
  一个仓库，只授予 **Actions: write**；不要给 Contents、Workflows 或组织级权限。
- PAT 设置 **90 天过期**，并每 90 天轮换一次：
  1. GitHub → Settings → Developer settings → Fine-grained tokens 新建同权限令牌
  2. `npx wrangler secret put GITHUB_TOKEN` 更新
  3. 在 Cloudflare Actions 日志确认下一次定时触发成功
  4. 回到 GitHub 撤销旧令牌
- `MANUAL_TRIGGER_TOKEN` 使用独立随机值，不与 PAT 复用；轮换方式同样是
  `npx wrangler secret put MANUAL_TRIGGER_TOKEN`。
- 如任一令牌泄露，立即在 GitHub / Cloudflare 撤销并重新部署 Secret。
