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
- PAT 只授予目标仓库的 Actions: write，不要给 Contents 权限。
- 如 PAT 泄露，立即在 GitHub Settings → Developer settings 中撤销并重新
  `wrangler secret put GITHUB_TOKEN`。
