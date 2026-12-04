// Reusable Level-5 Compose evidence helpers installed per-job in .git/
// Zero external dependencies; uses Node 22+ built-ins, Playwright Page, and pre-installed ffmpeg.

import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const SAFE_FILE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,120}\.(?:png|webm|mp4)$/;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function consumeMailpitOtp(mailpitUrl, email, timeoutMs = 25_000) {
  const base = mailpitUrl.replace(/\/+$/, "");
  const query = encodeURIComponent(`to:${email}`);
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const search = await fetch(`${base}/api/v1/search?query=${query}`);
      if (search.ok) {
        const summary = await search.json();
        const message = summary?.messages?.[0];
        if (message?.ID) {
          const detail = await fetch(`${base}/api/v1/message/${message.ID}`);
          if (detail.ok) {
            const body = await detail.json();
            const match = /\b(\d{6})\b/.exec(body?.Text ?? body?.HTML ?? "");
            if (match?.[1]) {
              await fetch(`${base}/api/v1/messages`, {
                method: "DELETE",
                headers: { "content-type": "application/json" },
                body: JSON.stringify({ ids: [message.ID] }),
              });
              return match[1];
            }
          }
        }
      }
    } catch {
      // Transient retry until deadline
    }
    await sleep(400);
  }
  throw new Error(`No 6-digit OTP arrived in Mailpit for ${email} within ${timeoutMs}ms`);
}

/**
 * Sign in via Banter's real /login -> password -> Mailpit OTP -> /app flow.
 * Returns { bearer } (string | null) captured from auth responses if present.
 */
export async function signInWithOtp(
  page,
  {
    baseUrl = process.env.AUTOFIX_EVIDENCE_BASE_URL,
    mailpitUrl = process.env.AUTOFIX_EVIDENCE_MAILPIT_URL,
    email = process.env.AUTOFIX_EVIDENCE_ADMIN_EMAIL,
    password = process.env.AUTOFIX_EVIDENCE_ADMIN_PASSWORD,
    timeoutMs = 30_000,
  } = {},
) {
  if (!baseUrl || !mailpitUrl || !email || !password) {
    throw new Error("signInWithOtp requires baseUrl, mailpitUrl, email, and password");
  }
  const origin = baseUrl.replace(/\/+$/, "");
  let bearer = null;
  const onResponse = async (res) => {
    const url = res.url();
    if (res.ok() && /\/api\/v1\/auth\/(mfa\/verify|verify-otp|login|refresh)/.test(url)) {
      try {
        const data = await res.json();
        const token = data?.access_token ?? data?.accessToken ?? data?.token ?? null;
        if (typeof token === "string" && token.length > 0) {
          bearer = token;
        }
      } catch {
        // Non-JSON or discarded response body
      }
    }
  };
  page.on("response", onResponse);
  try {
    await page.goto(`${origin}/login`, { waitUntil: "domcontentloaded", timeout: timeoutMs });
    await page.locator("#email").fill(email);
    await page.locator("#password").fill(password);
    await page.locator('button[type="submit"]').first().click();

    const otpField = page.locator("#otp");
    await otpField.waitFor({ state: "visible", timeout: timeoutMs });
    const code = await consumeMailpitOtp(mailpitUrl, email, Math.min(timeoutMs, 25_000));
    await otpField.fill(code);
    await page.locator('button[type="submit"]').first().click();

    await page.waitForURL(/\/app(\/|$)/, { timeout: timeoutMs });
    return { bearer };
  } finally {
    page.off("response", onResponse);
  }
}

/**
 * Make a JSON API request against the Compose stack using Playwright's request context
 * (sharing cookies) with optional Bearer token.
 */
export async function apiJson(page, bearer, method, apiPath, opts = {}) {
  const base = (opts.baseUrl || process.env.AUTOFIX_EVIDENCE_BASE_URL || "").replace(/\/+$/, "");
  if (!base) {
    throw new Error("apiJson requires opts.baseUrl or AUTOFIX_EVIDENCE_BASE_URL");
  }
  const url = /^https?:\/\//.test(apiPath)
    ? apiPath
    : `${base}${apiPath.startsWith("/") ? "" : "/"}${apiPath}`;
  const headers = { ...(opts.headers || {}) };
  if (bearer) {
    headers.Authorization = `Bearer ${bearer}`;
  }
  const fetchOpts = { method: method.toUpperCase(), headers };
  if (opts.body !== undefined) {
    headers["Content-Type"] = headers["Content-Type"] || "application/json";
    fetchOpts.data = opts.body;
  }
  const res = await page.request.fetch(url, fetchOpts);
  const text = await res.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok() && !opts.allowError) {
    throw new Error(`apiJson ${method.toUpperCase()} ${apiPath} failed with HTTP ${res.status()}`);
  }
  return { status: res.status(), ok: res.ok(), data };
}

/**
 * Convert a Playwright WebM recording to a compact H.264 MP4 (<30s) using pre-installed ffmpeg.
 */
export function convertWebmToMp4(
  webmPath,
  mp4Path,
  { startSec = 0, maxDurationSec = 28, crf = 28 } = {},
) {
  if (!fs.existsSync(webmPath)) {
    throw new Error(`Input WebM file does not exist: ${webmPath}`);
  }
  const args = ["-y", "-hide_banner", "-loglevel", "error"];
  if (Number(startSec) > 0) {
    args.push("-ss", String(startSec));
  }
  args.push("-i", String(webmPath));
  if (Number(maxDurationSec) > 0) {
    args.push("-t", String(maxDurationSec));
  }
  args.push(
    "-an",
    "-c:v",
    "libx264",
    "-pix_fmt",
    "yuv420p",
    "-preset",
    "veryfast",
    "-crf",
    String(crf),
    "-movflags",
    "+faststart",
    String(mp4Path),
  );
  execFileSync("ffmpeg", args, { stdio: ["ignore", "pipe", "pipe"], timeout: 120_000 });
  const fd = fs.openSync(mp4Path, "r");
  try {
    const head = Buffer.alloc(12);
    fs.readSync(fd, head, 0, 12, 0);
    if (head.subarray(4, 8).toString("ascii") !== "ftyp") {
      throw new Error(`Converted MP4 failed header check: ${mp4Path}`);
    }
  } finally {
    fs.closeSync(fd);
  }
  return mp4Path;
}

/**
 * Validate and write `${evidenceDir}/manifest.json` for worker collection & GitLab upload.
 */
export function writeManifest(evidenceDir, seed, claims) {
  if (!evidenceDir) {
    throw new Error("writeManifest requires evidenceDir (process.env.AUTOFIX_EVIDENCE_DIR)");
  }
  if (!Array.isArray(claims) || claims.length < 1 || claims.length > 32) {
    throw new Error("writeManifest requires 1..32 claims");
  }
  const normalized = claims.map((entry, idx) => {
    const claim = String(entry?.claim ?? "").trim();
    if (!claim) {
      throw new Error(`Claim at index ${idx} requires a non-empty 'claim' string`);
    }
    const files = Array.isArray(entry.files) ? entry.files.map(String) : [];
    for (const fname of files) {
      if (!SAFE_FILE.test(fname)) {
        throw new Error(`Invalid evidence filename ${JSON.stringify(fname)}`);
      }
      const fpath = path.join(evidenceDir, fname);
      if (!fs.existsSync(fpath)) {
        throw new Error(`Evidence file listed in manifest does not exist: ${fname}`);
      }
    }
    return {
      claim,
      result: String(entry.result ?? "PASS").trim() || "PASS",
      level: String(entry.level ?? "5").trim() || "5",
      record: String(entry.record ?? "").trim(),
      files,
    };
  });
  const payload = {
    seed: String(seed || "admin-setup").trim() || "admin-setup",
    claims: normalized,
  };
  const outPath = path.join(evidenceDir, "manifest.json");
  fs.writeFileSync(outPath, JSON.stringify(payload, null, 2) + "\n", { mode: 0o600 });
  return outPath;
}
