import assert from "node:assert/strict";
import { timingSafeEqual } from "node:crypto";
import path from "node:path";
import { pathToFileURL } from "node:url";

// Cloudflare Workers exposes crypto.subtle.timingSafeEqual; bridge to Node's crypto.timingSafeEqual for local/CI tests.
if (typeof globalThis.crypto?.subtle?.timingSafeEqual !== "function") {
  globalThis.crypto.subtle.timingSafeEqual = (a, b) =>
    timingSafeEqual(Buffer.from(a), Buffer.from(b));
}

const workerPath = path.resolve("cloudflare/feedback-worker/worker.js");
const { default: worker } = await import(pathToFileURL(workerPath).href);

const TOKEN = "test-admin-secret-987654";
const sampleMeta = {
  id: "FB-20261207-AABBCCDD",
  prefix: "feedbacks/2026-12/FB-20261207-AABBCCDD",
  received_at: "2026-12-07T12:00:00.000Z",
  category: "bug",
  title: "Test Feedback",
  description: "Something happened",
  contact: "",
  app_version: "1.0.2",
  install_mode: "portable",
  os_info: "Windows 11",
  has_attachment: true,
  attachment_key: "feedbacks/2026-12/FB-20261207-AABBCCDD/diagnostics.zip",
  attachment_size: 4096,
};

const deletedKeys = [];
const env = {
  ADMIN_TOKEN: TOKEN,
  FEEDBACK_BUCKET: {
    async list() {
      return {
        objects: [
          {
            key: `${sampleMeta.prefix}/meta.json`,
            uploaded: sampleMeta.received_at,
          },
        ],
      };
    },
    async get(key) {
      if (key === `${sampleMeta.prefix}/meta.json`) {
        return { async json() { return sampleMeta; } };
      }
      if (key === sampleMeta.attachment_key) {
        return {
          body: new Uint8Array([0x50, 0x4b, 0x03, 0x04]),
          writeHttpMetadata(headers) {
            headers.set("Content-Type", "application/zip");
          },
        };
      }
      return null;
    },
    async delete(keys) {
      deletedKeys.push(...keys);
    },
  },
};
const ctx = { waitUntil() {} };

// 1. Health endpoint works publicly
{
  const resp = await worker.fetch(new Request("https://feedback.example.com/health"), env, ctx);
  assert.equal(resp.status, 200);
  const body = await resp.json();
  assert.equal(body.ok, true);
}

// 2. Query string ?token= must be rejected on both HTML and API admin routes
{
  const rHtml = await worker.fetch(
    new Request(`https://feedback.example.com/admin?token=${TOKEN}`),
    env,
    ctx,
  );
  assert.equal(rHtml.status, 401);
  assert.equal(rHtml.headers.get("Referrer-Policy"), "no-referrer");
  assert.equal(rHtml.headers.get("X-Frame-Options"), "DENY");
  assert.equal(rHtml.headers.get("X-Content-Type-Options"), "nosniff");

  const rApi = await worker.fetch(
    new Request(`https://feedback.example.com/admin/api/list?token=${TOKEN}`),
    env,
    ctx,
  );
  assert.equal(rApi.status, 401);
}

// 3. Invalid login rejected, valid login issues HttpOnly + Secure + SameSite=Strict cookie
let sessionCookie = "";
{
  const badForm = new FormData();
  badForm.set("token", "wrong-token");
  const rBad = await worker.fetch(
    new Request("https://feedback.example.com/admin/login", { method: "POST", body: badForm }),
    env,
    ctx,
  );
  assert.equal(rBad.status, 401);

  const okForm = new FormData();
  okForm.set("token", TOKEN);
  const rOk = await worker.fetch(
    new Request("https://feedback.example.com/admin/login", { method: "POST", body: okForm }),
    env,
    ctx,
  );
  assert.equal(rOk.status, 303);
  assert.equal(rOk.headers.get("Location"), "/admin");
  const setCookie = rOk.headers.get("Set-Cookie") || "";
  assert.match(setCookie, /HttpOnly/);
  assert.match(setCookie, /SameSite=Strict/);
  assert.match(setCookie, /Secure/);
  assert.match(setCookie, /Path=\/admin/);
  sessionCookie = setCookie.split(";")[0];
}

// 4. Cookie-authenticated /admin renders cleanly without leaking token in HTML or download links
{
  const resp = await worker.fetch(
    new Request("https://feedback.example.com/admin", { headers: { Cookie: sessionCookie } }),
    env,
    ctx,
  );
  assert.equal(resp.status, 200);
  const html = await resp.text();
  assert.ok(!html.includes(TOKEN), "ADMIN_TOKEN must never appear in rendered HTML");
  assert.ok(!html.includes("&token="), "Download links must not embed token query parameters");
  assert.ok(html.includes("/admin/download?key="));
}

// 5. Attachment download enforces valid key & rejects traversal
{
  const rBad = await worker.fetch(
    new Request("https://feedback.example.com/admin/download?key=feedbacks/../secret/diagnostics.zip", {
      headers: { Cookie: sessionCookie },
    }),
    env,
    ctx,
  );
  assert.equal(rBad.status, 400);

  const rOk = await worker.fetch(
    new Request(
      `https://feedback.example.com/admin/download?key=${encodeURIComponent(sampleMeta.attachment_key)}`,
      { headers: { Cookie: sessionCookie } },
    ),
    env,
    ctx,
  );
  assert.equal(rOk.status, 200);
  assert.equal(rOk.headers.get("Referrer-Policy"), "no-referrer");
}

// 6. DELETE with Cookie enforces same-origin CSRF protection; Bearer works without Origin
{
  const targetUrl = `https://feedback.example.com/admin/api/item?prefix=${encodeURIComponent(sampleMeta.prefix)}`;
  const rCsrf = await worker.fetch(
    new Request(targetUrl, {
      method: "DELETE",
      headers: { Cookie: sessionCookie, Origin: "https://evil.example.net" },
    }),
    env,
    ctx,
  );
  assert.equal(rCsrf.status, 403);

  const rSameOrigin = await worker.fetch(
    new Request(targetUrl, {
      method: "DELETE",
      headers: { Cookie: sessionCookie, Origin: "https://feedback.example.com" },
    }),
    env,
    ctx,
  );
  assert.equal(rSameOrigin.status, 200);

  const rBearer = await worker.fetch(
    new Request(targetUrl, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${TOKEN}` },
    }),
    env,
    ctx,
  );
  assert.equal(rBearer.status, 200);
  assert.ok(deletedKeys.includes(`${sampleMeta.prefix}/meta.json`));
}

// 7. Logout clears cookie
{
  const resp = await worker.fetch(
    new Request("https://feedback.example.com/admin/logout", { method: "POST" }),
    env,
    ctx,
  );
  assert.equal(resp.status, 303);
  assert.match(resp.headers.get("Set-Cookie") || "", /Max-Age=0/);
}

console.log("[CI] Feedback Worker auth & security tests passed (7 suites)");
