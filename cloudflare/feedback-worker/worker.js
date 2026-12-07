/**
 * MaaDeltaForce Feedback Collector Worker (Cloudflare Workers + R2)
 *
 * Endpoints:
 *   GET  /health                     - Health check
 *   POST /api/feedback               - Public feedback submission (multipart/form-data, optional <=5MB .zip)
 *   GET  /admin                      - Protected admin dashboard (requires ADMIN_TOKEN)
 *   GET  /admin/api/list             - Protected JSON list of recent feedbacks
 *   GET  /admin/download?key=...     - Protected download of sanitized diagnostics .zip
 *   DELETE /admin/api/item?prefix=.. - Protected delete of a feedback entry
 *
 * Optional Secrets (configure via Wrangler or Cloudflare Dashboard):
 *   ADMIN_TOKEN  (required for /admin)
 *   WEBHOOK_URL  (optional Feishu / DingTalk / WeCom / generic JSON webhook notification)
 */

const MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024; // 5 MB
const RATE_LIMIT_WINDOW_SEC = 600; // 10 min
const RATE_LIMIT_MAX_REQ = 5;
const ADMIN_COOKIE_NAME = "maadf_admin";
const ADMIN_COOKIE_MAX_AGE = 43200; // 12 hours
const ADMIN_SECURITY_HEADERS = {
  "Cache-Control": "no-store",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
};

const VALID_CATEGORIES = new Set(["bug", "cloud", "ui", "suggestion", "other"]);

function jsonResp(payload, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...extraHeaders,
    },
  });
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function generateFeedbackId() {
  const now = new Date();
  const y = now.getUTCFullYear();
  const m = String(now.getUTCMonth() + 1).padStart(2, "0");
  const d = String(now.getUTCDate()).padStart(2, "0");
  const bytes = new Uint8Array(4);
  crypto.getRandomValues(bytes);
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0"))
    .join("")
    .toUpperCase();
  return {
    id: `FB-${y}${m}${d}-${hex}`,
    monthKey: `${y}-${m}`,
    iso: now.toISOString(),
  };
}

function timingSafeEqualStr(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const enc = new TextEncoder();
  const ba = enc.encode(a);
  const bb = enc.encode(b);
  if (ba.byteLength !== bb.byteLength) return false;
  return crypto.subtle.timingSafeEqual(ba, bb);
}

function parseCookies(request) {
  const raw = request.headers.get("Cookie") || "";
  const map = new Map();
  for (const part of raw.split(";")) {
    const idx = part.indexOf("=");
    if (idx <= 0) continue;
    const k = part.slice(0, idx).trim();
    const v = part.slice(idx + 1).trim();
    if (k) {
      try {
        map.set(k, decodeURIComponent(v));
      } catch {
        map.set(k, v);
      }
    }
  }
  return map;
}

function buildAdminCookie(value, maxAge, url) {
  const secure = url.protocol === "https:" ? "; Secure" : "";
  return `${ADMIN_COOKIE_NAME}=${encodeURIComponent(value)}; Path=/admin; HttpOnly; SameSite=Strict; Max-Age=${maxAge}${secure}`;
}

function verifyAdminAuth(request, env) {
  const expected = env.ADMIN_TOKEN;
  if (!expected) return { ok: false, method: "" };
  const authHeader = request.headers.get("Authorization") || "";
  if (authHeader.startsWith("Bearer ")) {
    const token = authHeader.slice(7).trim();
    if (timingSafeEqualStr(token, expected)) return { ok: true, method: "bearer" };
  }
  const cookies = parseCookies(request);
  const cookieToken = cookies.get(ADMIN_COOKIE_NAME) || "";
  if (cookieToken && timingSafeEqualStr(cookieToken, expected)) {
    return { ok: true, method: "cookie" };
  }
  return { ok: false, method: "" };
}

function isSameOriginRequest(request, url) {
  const origin = request.headers.get("Origin");
  if (!origin) return false;
  return origin === url.origin;
}

async function checkRateLimit(request) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const bucket = Math.floor(Date.now() / 1000 / RATE_LIMIT_WINDOW_SEC);
  const cacheKey = new Request(`https://rate-limit.internal/maadf-feedback/${encodeURIComponent(ip)}/${bucket}`);
  const cache = caches.default;
  const hit = await cache.match(cacheKey);
  let count = 0;
  if (hit) {
    count = Number.parseInt(await hit.text(), 10) || 0;
  }
  if (count >= RATE_LIMIT_MAX_REQ) {
    return { allowed: false, ip, count };
  }
  await cache.put(
    cacheKey,
    new Response(String(count + 1), {
      headers: { "Cache-Control": `max-age=${RATE_LIMIT_WINDOW_SEC}` },
    })
  );
  return { allowed: true, ip, count: count + 1 };
}

function isZipMagic(buf) {
  if (!buf || buf.byteLength < 4) return false;
  const u8 = new Uint8Array(buf, 0, 4);
  return u8[0] === 0x50 && u8[1] === 0x4b && (u8[2] === 0x03 || u8[2] === 0x05) && (u8[3] === 0x04 || u8[3] === 0x06);
}

async function sendWebhookNotification(env, meta) {
  if (!env.WEBHOOK_URL) return;
  const text = [
    `[MaaDeltaForce 新反馈] ${meta.id}`,
    `分类: ${meta.category} | 版本: v${meta.app_version || "unknown"} (${meta.install_mode || "-"})`,
    `标题: ${meta.title}`,
    `内容: ${(meta.description || "").slice(0, 300)}`,
    meta.contact ? `联系: ${meta.contact}` : "",
    meta.has_attachment ? `附件: diagnostics.zip (${Math.round((meta.attachment_size || 0) / 1024)} KB)` : "附件: 无",
  ]
    .filter(Boolean)
    .join("\n");

  try {
    await fetch(env.WEBHOOK_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json; charset=utf-8" },
      body: JSON.stringify({
        msg_type: "text",
        msgtype: "text",
        title: `MaaDeltaForce 反馈 ${meta.id}`,
        content: { text },
        text: { content: text },
      }),
    });
  } catch (err) {
    console.error(JSON.stringify({ event: "webhook_error", id: meta.id, error: String(err) }));
  }
}

async function handleSubmit(request, env, ctx) {
  const contentLen = Number.parseInt(request.headers.get("Content-Length") || "0", 10);
  if (contentLen > MAX_ATTACHMENT_BYTES + 256 * 1024) {
    return jsonResp({ ok: false, error: "请求体过大，附件上限 5 MB" }, 413);
  }

  const rl = await checkRateLimit(request);
  if (!rl.allowed) {
    return jsonResp({ ok: false, error: "提交过于频繁，请 10 分钟后再试" }, 429);
  }

  let form;
  try {
    form = await request.formData();
  } catch {
    return jsonResp({ ok: false, error: "请求格式必须为 multipart/form-data" }, 400);
  }

  const rawCategory = String(form.get("category") || "bug").trim().toLowerCase();
  const category = VALID_CATEGORIES.has(rawCategory) ? rawCategory : "other";
  const title = String(form.get("title") || "").trim().slice(0, 120);
  const description = String(form.get("description") || "").trim().slice(0, 6000);
  const contact = String(form.get("contact") || "").trim().slice(0, 120);
  const appVersion = String(form.get("app_version") || "").trim().slice(0, 32);
  const installMode = String(form.get("install_mode") || "").trim().slice(0, 32);
  const osInfo = String(form.get("os_info") || "").trim().slice(0, 160);

  if (!title && !description) {
    return jsonResp({ ok: false, error: "请至少填写问题标题或详细描述" }, 400);
  }

  const { id, monthKey, iso } = generateFeedbackId();
  const prefix = `feedbacks/${monthKey}/${id}`;
  let hasAttachment = false;
  let attachmentSize = 0;
  let attachmentKey = "";

  const file = form.get("attachment");
  if (file && typeof file !== "string" && file.size > 0) {
    if (file.size > MAX_ATTACHMENT_BYTES) {
      return jsonResp({ ok: false, error: "诊断附件超过 5 MB 限制" }, 413);
    }
    const buf = await file.arrayBuffer();
    if (!isZipMagic(buf)) {
      return jsonResp({ ok: false, error: "仅支持上传脱敏诊断 .zip 压缩包" }, 400);
    }
    attachmentKey = `${prefix}/diagnostics.zip`;
    await env.FEEDBACK_BUCKET.put(attachmentKey, buf, {
      httpMetadata: {
        contentType: "application/zip",
        contentDisposition: `attachment; filename="${id}-diagnostics.zip"`,
      },
      customMetadata: {
        feedback_id: id,
        app_version: appVersion,
      },
    });
    hasAttachment = true;
    attachmentSize = buf.byteLength;
  }

  const meta = {
    id,
    prefix,
    received_at: iso,
    category,
    title: title || "(无标题)",
    description,
    contact,
    app_version: appVersion,
    install_mode: installMode,
    os_info: osInfo,
    country: request.cf?.country || "",
    has_attachment: hasAttachment,
    attachment_key: attachmentKey,
    attachment_size: attachmentSize,
  };

  await env.FEEDBACK_BUCKET.put(`${prefix}/meta.json`, JSON.stringify(meta, null, 2), {
    httpMetadata: { contentType: "application/json; charset=utf-8" },
  });

  console.log(
    JSON.stringify({
      event: "feedback_received",
      id,
      category,
      app_version: appVersion,
      has_attachment: hasAttachment,
      attachment_size: attachmentSize,
    })
  );

  ctx.waitUntil(sendWebhookNotification(env, meta));

  return jsonResp({
    ok: true,
    id,
    received_at: iso,
    has_attachment: hasAttachment,
    attachment_size: attachmentSize,
    message: `反馈已成功提交（单号 ${id}），感谢支持！`,
  });
}

async function listFeedbackMetas(env, limit = 50) {
  const listed = await env.FEEDBACK_BUCKET.list({ prefix: "feedbacks/", limit: 500 });
  const metaObjs = (listed.objects || [])
    .filter((o) => o.key.endsWith("/meta.json"))
    .sort((a, b) => new Date(b.uploaded).getTime() - new Date(a.uploaded).getTime())
    .slice(0, limit);

  const items = [];
  for (const obj of metaObjs) {
    try {
      const data = await env.FEEDBACK_BUCKET.get(obj.key);
      if (data) {
        items.push(await data.json());
      }
    } catch {
      // ignore corrupted entry
    }
  }
  return items;
}

function renderAdminLoginHtml(errorMsg = "") {
  const errBlock = errorMsg ? `<div class="err">${escapeHtml(errorMsg)}</div>` : "";
  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>MaaDeltaForce 管理登录</title>
<style>
  body { background:#0f141b; color:#e5e7eb; font-family:"Segoe UI","Microsoft YaHei UI",sans-serif; margin:0; padding:48px 16px; }
  .box { max-width:400px; margin:0 auto; background:#18202b; border:1px solid rgba(255,255,255,0.08); border-radius:12px; padding:24px; }
  h1 { font-size:20px; margin:0 0 8px; color:#34d399; }
  p { color:#9ca3af; font-size:13px; margin:0 0 18px; line-height:1.5; }
  input { width:100%; box-sizing:border-box; padding:10px 12px; border-radius:8px; border:1px solid rgba(255,255,255,0.16); background:#0d1117; color:#e5e7eb; font-size:14px; margin-bottom:14px; }
  button { width:100%; background:#059669; color:#fff; border:none; padding:10px 14px; border-radius:8px; font-size:14px; font-weight:600; cursor:pointer; }
  button:hover { background:#10b981; }
  .err { background:rgba(248,113,113,0.15); border:1px solid rgba(248,113,113,0.4); color:#fca5a5; padding:8px 10px; border-radius:8px; font-size:13px; margin-bottom:14px; }
</style>
</head>
<body>
  <div class="box">
    <h1>MaaDeltaForce 反馈后台</h1>
    <p>请输入管理员令牌（将以 HttpOnly Cookie 会话登录，不再通过 URL 暴露密钥）。</p>
    ${errBlock}
    <form method="POST" action="/admin/login">
      <input type="password" name="token" placeholder="ADMIN_TOKEN" autocomplete="current-password" required autofocus />
      <button type="submit">登录后台</button>
    </form>
  </div>
</body>
</html>`;
}

function renderAdminHtml(items) {
  const rows = items.length
    ? items
        .map((it) => {
          const dlBtn = it.has_attachment
            ? `<a class="btn" href="/admin/download?key=${encodeURIComponent(it.attachment_key)}">下载诊断包 (${Math.max(1, Math.round((it.attachment_size || 0) / 1024))} KB)</a>`
            : `<span class="muted">无附件</span>`;
          return `
            <div class="card">
              <div class="row">
                <div>
                  <span class="badge">${escapeHtml(it.category)}</span>
                  <strong>${escapeHtml(it.title)}</strong>
                  <span class="id">${escapeHtml(it.id)}</span>
                </div>
                <div class="muted">${escapeHtml(it.received_at)}</div>
              </div>
              <div class="meta">
                版本: v${escapeHtml(it.app_version || "-")} (${escapeHtml(it.install_mode || "-")}) |
                系统: ${escapeHtml(it.os_info || "-")}
                ${it.contact ? ` | 联系: ${escapeHtml(it.contact)}` : ""}
              </div>
              <pre class="desc">${escapeHtml(it.description || "(无详细描述)")}</pre>
              <div class="actions">${dlBtn}</div>
            </div>
          `;
        })
        .join("\n")
    : `<div class="card muted">暂无反馈记录。</div>`;

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>MaaDeltaForce 用户反馈管理</title>
<style>
  body { background:#0f141b; color:#e5e7eb; font-family:"Segoe UI","Microsoft YaHei UI",sans-serif; margin:0; padding:24px; }
  .wrap { max-width:960px; margin:0 auto; }
  .topbar { display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:6px; }
  h1 { font-size:22px; margin:0; color:#34d399; }
  .sub { color:#9ca3af; font-size:13px; margin-bottom:20px; }
  .card { background:#18202b; border:1px solid rgba(255,255,255,0.08); border-radius:10px; padding:16px; margin-bottom:14px; }
  .row { display:flex; justify-content:space-between; align-items:center; gap:12px; flex-wrap:wrap; }
  .badge { background:rgba(0,200,150,0.16); color:#34d399; border:1px solid rgba(0,200,150,0.35); border-radius:6px; padding:2px 8px; font-size:12px; margin-right:8px; }
  .id { color:#60a5fa; font-family:Consolas,monospace; font-size:12px; margin-left:8px; }
  .meta { color:#9ca3af; font-size:12px; margin-top:8px; }
  .desc { background:#0d1117; border-radius:8px; padding:10px 12px; white-space:pre-wrap; word-break:break-word; font-size:13px; line-height:1.55; margin:10px 0; }
  .actions { display:flex; gap:10px; align-items:center; }
  .btn { display:inline-block; background:#059669; color:#fff; text-decoration:none; padding:6px 12px; border-radius:6px; font-size:13px; font-weight:600; border:none; cursor:pointer; }
  .btn:hover { background:#10b981; }
  .btn-ghost { background:#243041; color:#cbd5e1; }
  .btn-ghost:hover { background:#334155; }
  .muted { color:#9ca3af; font-size:13px; }
</style>
</head>
<body>
  <div class="wrap">
    <div class="topbar">
      <h1>MaaDeltaForce 用户反馈后台</h1>
      <form method="POST" action="/admin/logout" style="margin:0;">
        <button class="btn btn-ghost" type="submit">退出登录</button>
      </form>
    </div>
    <div class="sub">共展示最近 ${items.length} 条反馈（所有诊断包已在客户端完成自动脱敏）</div>
    ${rows}
  </div>
</body>
</html>`;
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && (path === "/health" || path === "/")) {
      return jsonResp({ ok: true, service: "maadf-feedback" });
    }

    if (request.method === "POST" && path === "/api/feedback") {
      return handleSubmit(request, env, ctx);
    }

    if (path.startsWith("/admin")) {
      if (request.method === "POST" && path === "/admin/login") {
        let token = "";
        try {
          const form = await request.formData();
          token = String(form.get("token") || "").trim();
        } catch {
          token = "";
        }
        if (!env.ADMIN_TOKEN || !timingSafeEqualStr(token, env.ADMIN_TOKEN)) {
          return new Response(renderAdminLoginHtml("管理员令牌无效，请重试。"), {
            status: 401,
            headers: {
              "Content-Type": "text/html; charset=utf-8",
              ...ADMIN_SECURITY_HEADERS,
            },
          });
        }
        return new Response(null, {
          status: 303,
          headers: {
            Location: "/admin",
            "Set-Cookie": buildAdminCookie(token, ADMIN_COOKIE_MAX_AGE, url),
            ...ADMIN_SECURITY_HEADERS,
          },
        });
      }

      if (request.method === "POST" && path === "/admin/logout") {
        return new Response(null, {
          status: 303,
          headers: {
            Location: "/admin",
            "Set-Cookie": buildAdminCookie("", 0, url),
            ...ADMIN_SECURITY_HEADERS,
          },
        });
      }

      const auth = verifyAdminAuth(request, env);
      if (!auth.ok) {
        if (request.method === "GET" && path === "/admin") {
          return new Response(renderAdminLoginHtml(), {
            status: 401,
            headers: {
              "Content-Type": "text/html; charset=utf-8",
              ...ADMIN_SECURITY_HEADERS,
            },
          });
        }
        return jsonResp({ ok: false, error: "Unauthorized" }, 401, ADMIN_SECURITY_HEADERS);
      }

      if (request.method === "GET" && path === "/admin") {
        const items = await listFeedbackMetas(env, 50);
        return new Response(renderAdminHtml(items), {
          headers: {
            "Content-Type": "text/html; charset=utf-8",
            ...ADMIN_SECURITY_HEADERS,
          },
        });
      }

      if (request.method === "GET" && path === "/admin/api/list") {
        const items = await listFeedbackMetas(env, 50);
        return jsonResp({ ok: true, count: items.length, items }, 200, ADMIN_SECURITY_HEADERS);
      }

      if (request.method === "GET" && path === "/admin/download") {
        const key = url.searchParams.get("key") || "";
        if (!key.startsWith("feedbacks/") || !key.endsWith("/diagnostics.zip") || key.includes("..")) {
          return jsonResp({ ok: false, error: "Invalid attachment key" }, 400, ADMIN_SECURITY_HEADERS);
        }
        const obj = await env.FEEDBACK_BUCKET.get(key);
        if (!obj) {
          return jsonResp({ ok: false, error: "Not found" }, 404, ADMIN_SECURITY_HEADERS);
        }
        const headers = new Headers(ADMIN_SECURITY_HEADERS);
        obj.writeHttpMetadata(headers);
        headers.set("Cache-Control", "no-store");
        return new Response(obj.body, { headers });
      }

      if (request.method === "DELETE" && path === "/admin/api/item") {
        if (auth.method === "cookie" && !isSameOriginRequest(request, url)) {
          return jsonResp({ ok: false, error: "Forbidden cross-origin delete" }, 403, ADMIN_SECURITY_HEADERS);
        }
        const prefix = url.searchParams.get("prefix") || "";
        if (!prefix.startsWith("feedbacks/") || prefix.includes("..")) {
          return jsonResp({ ok: false, error: "Invalid prefix" }, 400, ADMIN_SECURITY_HEADERS);
        }
        await env.FEEDBACK_BUCKET.delete([`${prefix}/meta.json`, `${prefix}/diagnostics.zip`]);
        return jsonResp({ ok: true, deleted: prefix }, 200, ADMIN_SECURITY_HEADERS);
      }
    }

    return jsonResp({ ok: false, error: "Not found" }, 404);
  },
};
