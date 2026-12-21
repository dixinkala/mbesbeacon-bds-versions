/**
 * Cloudflare Worker：每小时检查官方版本，只有确实变化时才触发
 * mbesbeacon-bds-versions 的 update.yml。
 *
 * 为什么先比对：GitHub Actions 每次运行都要跑 checkout + Python，而官方一天
 * 只发几次版本；24 次/天的空跑既刷屏也没有信息量。比对失败时 fail-open，
 * 宁可多跑一次，也不让清单停止更新。
 *
 * 必需 Secret:
 *   GITHUB_TOKEN  fine-grained PAT，仅授予目标仓库 Actions: write
 * 可选 Secret:
 *   MANUAL_TRIGGER_TOKEN  手动 HTTP 触发的令牌；不配置则 fetch 返回 404
 *
 * 可选变量（wrangler.toml [vars]）:
 *   GITHUB_REPO / GITHUB_WORKFLOW / GITHUB_REF
 */

const LINKS_API = "https://net-secondary.web.minecraft-services.net/api/v1.0/download/links";
const VERSION_RE = /bedrock-server-(\d+(?:\.\d+){3})\.zip/i;
const FETCH_TIMEOUT_MS = 10000;
const PLATFORMS = ["windows", "linux"];

// links API 的 downloadType -> [platform, type]
const LINK_TYPES = {
  serverBedrockWindows: ["windows", "stable"],
  serverBedrockLinux: ["linux", "stable"],
  serverBedrockPreviewWindows: ["windows", "preview"],
  serverBedrockPreviewLinux: ["linux", "preview"],
};

function repoOf(env) {
  return env.GITHUB_REPO || "dixinkala/mbesbeacon-bds-versions";
}

function refOf(env) {
  return env.GITHUB_REF || "main";
}

export function manifestUrl(env) {
  return `https://raw.githubusercontent.com/${repoOf(env)}/${refOf(env)}/versions.json`;
}

/** 把 links API 的返回解析成 {windows: {stable, preview}, linux: {...}}。 */
export function parseLinks(payload) {
  const found = {};
  const links = payload?.result?.links ?? [];
  for (const link of links) {
    const kind = LINK_TYPES[link?.downloadType];
    if (!kind) continue;
    const match = VERSION_RE.exec(link?.downloadUrl || "");
    if (!match) continue;
    const [platform, type] = kind;
    found[platform] ??= {};
    found[platform][type] = match[1];
  }
  return found;
}

/** 比较清单里的当前版本与官方接口，返回差异列表（空表示无需更新）。 */
export function findDrift(manifest, current) {
  const drift = [];
  for (const platform of PLATFORMS) {
    for (const type of ["stable", "preview"]) {
      const want = current?.[platform]?.[type] ?? "";
      const have = manifest?.[platform]?.[type] ?? "";
      if (want !== have) {
        drift.push(`${platform}.${type}: ${have || "(空)"} -> ${want || "(空)"}`);
      }
    }
  }
  return drift;
}

async function fetchJson(url) {
  const response = await fetch(url, { signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) });
  if (!response.ok) {
    throw new Error(`请求失败 HTTP ${response.status}: ${url}`);
  }
  return response.json();
}

export async function dispatch(env) {
  const repo = repoOf(env);
  const workflow = env.GITHUB_WORKFLOW || "update.yml";
  const ref = refOf(env);
  const token = env.GITHUB_TOKEN;

  if (!token) {
    throw new Error("GITHUB_TOKEN secret is not configured");
  }

  const url = `https://api.github.com/repos/${repo}/actions/workflows/${workflow}/dispatches`;
  const response = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "mbes-manifest-cron",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ref }),
    signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
  });

  if (!response.ok) {
    const detail = (await response.text()).slice(0, 300);
    throw new Error(`GitHub dispatch failed: HTTP ${response.status} ${detail}`);
  }

  console.log(`Dispatched ${repo}/${workflow}@${ref}`);
}

/**
 * 比对后按需触发。比对本身出错时**照常触发**（fail-open）：
 * 宁可多跑一次工作流，也不能因为 Worker 的 bug 让版本清单停止更新。
 */
export async function checkAndDispatch(env) {
  let drift;
  try {
    const [manifest, links] = await Promise.all([fetchJson(manifestUrl(env)), fetchJson(LINKS_API)]);
    drift = findDrift(manifest, parseLinks(links));
  } catch (error) {
    const reason = `比对失败，直接触发：${error?.message ?? error}`;
    console.error(reason);
    await dispatch(env);
    return { dispatched: true, reason };
  }

  if (drift.length === 0) {
    return { dispatched: false, reason: "官方版本与清单一致" };
  }

  const reason = drift.join("; ");
  await dispatch(env);
  return { dispatched: true, reason };
}

export default {
  async scheduled(_controller, env, _ctx) {
    try {
      const result = await checkAndDispatch(env);
      console.log(result.dispatched ? `已触发更新（${result.reason}）` : `跳过：${result.reason}`);
    } catch (error) {
      // 定时触发没有调用方可以收到异常，必须自己吞掉并留日志，否则只会静默中断。
      console.error(`定时检查失败：${error?.message ?? error}`);
    }
  },

  async fetch(request, env, _ctx) {
    const expected = env.MANUAL_TRIGGER_TOKEN;
    if (!expected) {
      return new Response("Not Found", { status: 404 });
    }
    const provided = request.headers.get("X-Manual-Token") || "";
    if (provided !== expected) {
      return new Response("Forbidden", { status: 403 });
    }
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405, headers: { Allow: "POST" } });
    }
    try {
      await dispatch(env);
      return new Response("ok\n", { status: 200 });
    } catch (error) {
      console.error(`手动触发失败：${error?.message ?? error}`);
      return new Response(`failed: ${error?.message ?? error}\n`, { status: 502 });
    }
  },
};
