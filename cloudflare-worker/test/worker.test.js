import assert from "node:assert/strict";
import test from "node:test";

import worker, { checkAndDispatch, findDrift, manifestUrl, parseLinks } from "../src/index.js";

const ENV = {
  GITHUB_TOKEN: "token",
  GITHUB_REPO: "dixinkala/mbesbeacon-bds-versions",
  GITHUB_WORKFLOW: "update.yml",
  GITHUB_REF: "main",
};

const LINKS = {
  result: {
    links: [
      { downloadType: "serverBedrockWindows", downloadUrl: "https://cdn/bin-win/bedrock-server-1.26.71.1.zip" },
      { downloadType: "serverBedrockLinux", downloadUrl: "https://cdn/bin-linux/bedrock-server-1.26.71.1.zip" },
      {
        downloadType: "serverBedrockPreviewWindows",
        downloadUrl: "https://cdn/bin-win-preview/bedrock-server-1.27.0.22.zip",
      },
      {
        downloadType: "serverBedrockPreviewLinux",
        downloadUrl: "https://cdn/bin-linux-preview/bedrock-server-1.27.0.22.zip",
      },
    ],
  },
};

const MANIFEST = {
  windows: { stable: "1.26.71.1", preview: "1.27.0.22" },
  linux: { stable: "1.26.71.1", preview: "1.27.0.22" },
};

function jsonResponse(payload) {
  return new Response(JSON.stringify(payload), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * 按 URL 分派的假 fetch：记录所有的 dispatch 调用。
 * overrides 允许个别 URL 返回错误，用于测试 fail-open。
 */
function fakeFetch({ manifest = MANIFEST, links = LINKS, failLinks = null, failManifest = null, failDispatch = null } = {}) {
  const dispatched = [];
  const impl = async (url, init = {}) => {
    if (String(url).includes("/actions/workflows/") && String(url).endsWith("/dispatches")) {
      dispatched.push({ url, body: JSON.parse(init.body) });
      if (failDispatch) return new Response("boom", { status: 502 });
      return new Response(null, { status: 204 });
    }
    if (String(url).includes("download/links")) {
      if (failLinks) return new Response("down", { status: 503 });
      return jsonResponse(links);
    }
    if (String(url).includes("versions.json")) {
      if (failManifest) return new Response("nope", { status: 404 });
      return jsonResponse(manifest);
    }
    throw new Error(`未预期的请求: ${url}`);
  };
  return { impl, dispatched };
}

async function withFetch(options, fn) {
  const original = globalThis.fetch;
  const fake = fakeFetch(options);
  globalThis.fetch = fake.impl;
  try {
    return await fn(fake);
  } finally {
    globalThis.fetch = original;
  }
}

test("parseLinks 解析四种 downloadType", () => {
  const found = parseLinks(LINKS);
  assert.equal(found.windows.stable, "1.26.71.1");
  assert.equal(found.linux.stable, "1.26.71.1");
  assert.equal(found.windows.preview, "1.27.0.22");
  assert.equal(found.linux.preview, "1.27.0.22");
});

test("parseLinks 忽略未知类型与无版本号的 URL", () => {
  const payload = {
    result: {
      links: [
        { downloadType: "serverBedrockWindows", downloadUrl: "https://cdn/bin-win/bedrock-server-1.21.80.3.zip" },
        { downloadType: "serverBedrockJava", downloadUrl: "https://cdn/java/bedrock-server-9.9.9.9.zip" },
        { downloadType: "serverBedrockLinux", downloadUrl: "https://cdn/bin-linux/latest.zip" },
      ],
    },
  };
  const found = parseLinks(payload);
  assert.deepEqual(found, { windows: { stable: "1.21.80.3" } });
});

test("parseLinks 对空 payload 不抛异常", () => {
  assert.deepEqual(parseLinks({}), {});
  assert.deepEqual(parseLinks(null), {});
});

test("findDrift 一致时返回空数组", () => {
  assert.deepEqual(findDrift(MANIFEST, parseLinks(LINKS)), []);
});

test("findDrift 报告稳定版与预览版差异", () => {
  const current = { windows: { stable: "1.26.72.1", preview: "1.27.0.23" }, linux: { stable: "1.26.71.1" } };
  const drift = findDrift(MANIFEST, current);
  assert.ok(drift.some((line) => line.includes("windows.stable: 1.26.71.1 -> 1.26.72.1")));
  assert.ok(drift.some((line) => line.includes("windows.preview: 1.27.0.22 -> 1.27.0.23")));
  // linux.preview 官方没返回 → 也要报告差异，否则 3 小时清空窗口永远推进不下去
  assert.ok(drift.some((line) => line.includes("linux.preview: 1.27.0.22 -> (空)")));
});

test("checkAndDispatch 在无变化时不触发工作流", async () => {
  await withFetch({}, async ({ dispatched }) => {
    const result = await checkAndDispatch(ENV);
    assert.equal(result.dispatched, false);
    assert.equal(dispatched.length, 0);
  });
});

test("checkAndDispatch 在有变化时触发工作流", async () => {
  const manifest = { windows: { stable: "1.26.70.1", preview: "1.27.0.22" }, linux: { stable: "1.26.71.1" } };
  await withFetch({ manifest }, async ({ dispatched }) => {
    const result = await checkAndDispatch(ENV);
    assert.equal(result.dispatched, true);
    assert.equal(dispatched.length, 1);
    assert.deepEqual(dispatched[0].body, { ref: "main" });
  });
});

test("比对失败时 fail-open 仍然触发", async () => {
  await withFetch({ failLinks: true }, async ({ dispatched }) => {
    const result = await checkAndDispatch(ENV);
    assert.equal(result.dispatched, true);
    assert.match(result.reason, /比对失败/);
    assert.equal(dispatched.length, 1);
  });
});

test("清单读取失败时 fail-open 仍然触发", async () => {
  await withFetch({ failManifest: true }, async ({ dispatched }) => {
    const result = await checkAndDispatch(ENV);
    assert.equal(result.dispatched, true);
    assert.equal(dispatched.length, 1);
  });
});

test("scheduled 吞掉触发失败，不抛异常", async () => {
  const manifest = { windows: { stable: "1.26.70.1" }, linux: { stable: "1.26.71.1" } };
  await withFetch({ manifest, failDispatch: true }, async () => {
    await assert.doesNotReject(() => worker.scheduled({}, ENV, {}));
  });
});

test("scheduled 在无变化时安静跳过", async () => {
  await withFetch({}, async ({ dispatched }) => {
    await worker.scheduled({}, ENV, {});
    assert.equal(dispatched.length, 0);
  });
});

test("fetch 入口无令牌时返回 404", async () => {
  const response = await worker.fetch(new Request("https://worker/", { method: "POST" }), {}, {});
  assert.equal(response.status, 404);
});

test("fetch 入口令牌错误返回 403", async () => {
  const request = new Request("https://worker/", { method: "POST", headers: { "X-Manual-Token": "wrong" } });
  const response = await worker.fetch(request, { MANUAL_TRIGGER_TOKEN: "right" }, {});
  assert.equal(response.status, 403);
});

test("fetch 入口 GET 返回 405", async () => {
  const request = new Request("https://worker/", { headers: { "X-Manual-Token": "right" } });
  const response = await worker.fetch(request, { MANUAL_TRIGGER_TOKEN: "right" }, {});
  assert.equal(response.status, 405);
});

test("fetch 入口手动触发成功返回 200", async () => {
  await withFetch({}, async ({ dispatched }) => {
    const request = new Request("https://worker/", { method: "POST", headers: { "X-Manual-Token": "right" } });
    const response = await worker.fetch(request, { ...ENV, MANUAL_TRIGGER_TOKEN: "right" }, {});
    assert.equal(response.status, 200);
    assert.equal(dispatched.length, 1); // 手动入口无条件触发
  });
});

test("manifestUrl 跟随 env 里的仓库与分支", () => {
  assert.equal(
    manifestUrl({ GITHUB_REPO: "a/b", GITHUB_REF: "test" }),
    "https://raw.githubusercontent.com/a/b/test/versions.json",
  );
});
