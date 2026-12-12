/**
 * Cloudflare Worker：每小时触发 mbesbeacon-bds-versions 的 update.yml。
 *
 * 必需 Secret:
 *   GITHUB_TOKEN  fine-grained PAT，仅授予目标仓库 Actions: write
 * 可选 Secret:
 *   MANUAL_TRIGGER_TOKEN  手动 HTTP 触发的令牌；不配置则 fetch 返回 404
 *
 * 可选变量（wrangler.toml [vars]）:
 *   GITHUB_REPO / GITHUB_WORKFLOW / GITHUB_REF
 */
async function dispatch(env) {
  const repo = env.GITHUB_REPO || "dixinkala/mbesbeacon-bds-versions";
  const workflow = env.GITHUB_WORKFLOW || "update.yml";
  const ref = env.GITHUB_REF || "main";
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
  });

  if (!response.ok) {
    const detail = (await response.text()).slice(0, 300);
    throw new Error(`GitHub dispatch failed: HTTP ${response.status} ${detail}`);
  }

  console.log(`Dispatched ${repo}/${workflow}@${ref}`);
}

export default {
  async scheduled(_controller, env, _ctx) {
    await dispatch(env);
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
    await dispatch(env);
    return new Response("ok\n", { status: 200 });
  },
};
