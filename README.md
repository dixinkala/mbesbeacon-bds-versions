# mbesbeacon-bds-versions

MbesBeacon 使用的 **Minecraft 基岩版专用服务器（BDS）版本清单**，由 GitHub Actions 自动更新。

供 [MbesBeacon](https://github.com/dixinkala/MbesBeacon-Minecraft-Bedrock-Server) 作为版本列表数据源使用，
替代对第三方社区仓库的运行时依赖。

## 文件

| 文件 | 说明 |
|---|---|
| [`versions.json`](versions.json) | 版本清单（程序读取的就是它） |
| `windows/`、`windows_preview/`、`linux/`、`linux_preview/` | 每版本元数据（含 `download_url`、`sha1`、`size_in_bytes` 等） |
| [`scripts/update_versions.py`](scripts/update_versions.py) | 更新/校验脚本，仅用标准库 |
| [`scripts/sync_metadata.py`](scripts/sync_metadata.py) | 回填/校验 per-version 元数据 |
| [`scripts/notify_update.py`](scripts/notify_update.py) | 清单提交后发 GitHub 通知（issue 评论 + @ owner） |
| `.github/workflows/update.yml` | 定时 + 手动触发，拉官方接口并提交 |
| `.github/workflows/validate.yml` | push / PR 时校验结构、排序与元数据 |
| [`cloudflare-worker/`](cloudflare-worker/) | 外部每小时触发器：先比对官方版本，有变化才触发更新（GitHub schedule 被限流时使用） |

## 数据来源

只使用**官方接口**：

```
https://net-secondary.web.minecraft-services.net/api/v1.0/download/links
```

该接口返回 4 个 BDS 下载链接（Windows / Linux × 稳定版 / 预览版），版本号在 URL 中：

```
https://www.minecraft.net/bedrockdedicatedserver/bin-win/bedrock-server-1.26.66.1.zip
https://www.minecraft.net/bedrockdedicatedserver/bin-linux-preview/bedrock-server-1.26.70.26.zip
```

官方接口只提供**当前**稳定版与预览版，不提供历史版本列表。因此本清单是**累积式**的：

- 首次初始化时使用当时的公开版本清单作为种子
- 之后每次运行把新出现的版本并入，历史版本只增不减
- 因此清单不会因为官方接口变化而"丢掉"旧版本

## 清单结构

```jsonc
{
  "schema": 2,
  "generated_at": "2026-11-27T12:34:56Z",   // 仅在有变化时更新
  "cdn_root": "https://www.minecraft.net/bedrockdedicatedserver",
  "windows": {
    "stable": "1.26.66.1",                   // 当前稳定版
    "preview": "1.26.70.26",                 // 当前预览版（可能为空）
    "versions": ["1.6.0.15", "..."],         // 所有已知稳定版（升序）
    "preview_versions": ["1.26.70.26", "..."]// 所有已知预览版（升序）
  },
  "linux": { /* 同 windows */ }
}
```

约束（CI 会校验）：

- `schema` 固定为 `2`；`preview_missing_since` 替代旧的 `preview_missing_count`，旧字段读取方会拿到空值
- `generated_at` 为 `YYYY-MM-DDTHH:MM:SSZ`（UTC）
- `versions` / `preview_versions` 去重、按版本号数值升序
- `stable` 必须在 `versions` 中；`preview`（非空时）必须在 `preview_versions` 中
- `preview_missing_since` 为可选 UTC 时间；缺失超过 3 小时才清空 `preview` 指针，避免单次抖动和逐次计数的提交噪声

## 使用

### 程序侧

```python
url = "https://raw.githubusercontent.com/dixinkala/mbesbeacon-bds-versions/main/versions.json"
```

### 本地更新

```bash
python scripts/update_versions.py            # 拉官方接口，并入并写回
python scripts/update_versions.py --dry-run  # 只看会变什么
python scripts/update_versions.py --check    # 只校验现有清单
```

### 手动补一个版本

直接编辑 `versions.json`，把版本号按升序插入对应数组，并把 `generated_at` 改成当前 UTC 时间，
然后补齐元数据与摘要：

```bash
python scripts/sync_metadata.py        # 为新增版本补最小元数据
python scripts/backfill_sha1.py        # 从官方 CDN 补 sha1 / size_in_bytes
python scripts/update_versions.py --check
python scripts/sync_metadata.py --check
python scripts/backfill_sha1.py --check
```

### 同步 per-version 元数据

`windows/<version>.json` 等文件保存 `download_url`、`sha1`、`size_in_bytes`、
`release_notes` 等字段，全部由本仓库维护：

```bash
python scripts/sync_metadata.py          # 为缺失文件补最小元数据
python scripts/sync_metadata.py --check  # 校验存在性与字段
```

需要修复已有文件时用 `--overwrite`：它**只补缺失字段**，并把 `version` /
`platform` 按目录重写、把非 https 的 `download_url` 换回 CDN 模板，已有的
`sha1` / `size_in_bytes` / `date` 等采集型字段一律保留。确实要用最小字段整份
重写（会丢掉摘要）时才用 `--force-minimal`。

文件里不含 `type` 字段：stable / preview 由所在目录（`windows` 与
`windows_preview`）表达，消费端也不读它。

日常更新会先提交版本清单，再尝试为当前 stable/preview 回填摘要；摘要回填失败
不会阻断清单提交，只会写一条提示。`scripts/backfill_sha1.py` 从官方 CDN 下载缺失
版本的 ZIP 并计算 `sha1` / `size_in_bytes`，不依赖任何外部清单仓库。`--check`
除文件存在性外还会校验 `version`、`platform`、`download_url` 及 `sha1` /
`size_in_bytes` 的格式；CI 的摘要检查是提示性质，不阻断清单更新。

清单提交前会先跑一遍 `update_versions.py --check` 与 `sync_metadata.py --check`：
任一失败则**本次不提交**，工作流标红并在 Step Summary 里列出被拦下的文件和两条
校验输出；下一次定时触发会自动重试，修好即恢复。

如果不想让 Actions 下载 ZIP，可在仓库 Variables 设置 `SKIP_SHA1_BACKFILL=true`，
改为发布后手动运行 **Backfill SHA1** 工作流或本地 `backfill_sha1.py --current-only`。

### 更新通知

GitHub 已于 2026-10-15 停止发送仓库 push 事件的邮件通知，Watch 仓库不再能收到
「清单被提交」的提醒。所以清单提交成功后，`update.yml` 会运行
`scripts/notify_update.py`：

- 在固定标题的 issue「版本清单更新通知（自动）」下追加一条评论，正文列出四个
  指针、提交链接、运行链接和改动目录
- 该 issue 始终指派给仓库 owner，评论里也 @ owner，因此会进 GitHub 通知中心，
  并按个人通知设置发邮件（issue 被关闭则下次自动重开）
- 同一提交的短 sha 已出现过的评论会跳过，重跑不会刷屏

不想收到通知时，在仓库 Variables 里设置 `SKIP_NOTIFY=true` 即可跳过这一步（改回
`false` 或删掉该变量就恢复）。想先验证通知能到，手动触发 **Update version manifest**
并勾选 `notify_test`，会忽略去重立刻发一条。

补全历史摘要：

```bash
python scripts/backfill_sha1.py --check         # 查看仍缺多少
python scripts/backfill_sha1.py                 # 全部补全（逐个下载，不落盘）
python scripts/backfill_sha1.py --current-only  # 只补当前 stable/preview
python scripts/backfill_sha1.py --verify-sample 1  # 重下一次，核对 sha1/size 与官方包一致
```

**全量补全请在本地跑**：清单现在有 819 个版本，平均包大小约 66 MB，全部重下一次
是 **50 GB 以上**，GitHub 托管 runner 的 job 上限是 6 小时，跑不完。线上只用
**Backfill SHA1** 工作流分批补：把 `limit` 设成一个批次能完成的数量（例如 100），
跑完再触发下一批，`0` 表示不限（等于交给 job 超时）。工作流会把结果直接提交回
main，所以每批之间不用手工搬运。

每日 **SHA1 coverage** 工作流会检查全量覆盖，并随机抽取 1 个版本重新下载核对。
`--verify-sample N` 每次随机抽样：只有 `sha1` / `size_in_bytes` 与实际包**不一致**
才返回非零；单个样本下载失败只记为警告，全部样本都下载失败才判失败，避免官方
CDN 的瞬时故障把流水线刷红。

### 重新播种

如果清单需要从人工备份重建：

```bash
python scripts/update_versions.py --seed https://example.com/versions.json
```

种子只用于合并，不会被整体覆盖；已有版本不会丢失。

## 更新节奏

- 每小时：Cloudflare Worker 先比对官方版本与 `versions.json`，**有变化才**调用
  `workflow_dispatch`（见 [`cloudflare-worker/`](cloudflare-worker/)）；一致时只写一行日志，
  不产生 Actions 运行
- 每日兜底：GitHub Actions `cron: 17 4 * * *`
- 手动：Actions → **Update version manifest** → Run workflow
- 无变化时不产生提交（`generated_at` 不会空转）

> GitHub 对公开仓库的 scheduled workflow 存在调度限流；因此日常每小时更新
> 由外部 Worker 负责，GitHub 自带 schedule 只保留每日兜底。

## 许可

[MIT](LICENSE)。版本号与下载地址归 Mojang / Microsoft 所有，本仓库只做汇总。
