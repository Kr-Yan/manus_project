import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import type http from "node:http";
import { ROOM_CODE_ALPHABET, ROOM_CODE_LENGTH } from "../shared/constants.js";

/**
 * Generates a 256-bit room-scoped resume token (URL-safe base64, never logged or put in invite URLs).
 */
export function generateResumeToken(): string {
  return crypto.randomBytes(32).toString("base64url");
}

/**
 * Constant-time UTF-8 byte comparison for resume tokens (v1.2.1 I2).
 */
export function verifyResumeToken(expected: string, candidate: string): boolean {
  if (typeof expected !== "string" || typeof candidate !== "string") {
    return false;
  }
  const a = Buffer.from(expected, "utf8");
  const b = Buffer.from(candidate, "utf8");
  if (a.length === 0 || a.length !== b.length) {
    return false;
  }
  return crypto.timingSafeEqual(a, b);
}

/**
 * Generates an unambiguous 6-character uppercase room code.
 */
export function generateRoomCode(existing: ReadonlySet<string>): string {
  for (let attempt = 0; attempt < 32; attempt++) {
    const bytes = crypto.randomBytes(ROOM_CODE_LENGTH);
    let code = "";
    for (let i = 0; i < ROOM_CODE_LENGTH; i++) {
      code += ROOM_CODE_ALPHABET[bytes[i] % ROOM_CODE_ALPHABET.length];
    }
    if (!existing.has(code)) {
      return code;
    }
  }
  throw new Error("Failed to allocate unique room code");
}

interface ParsedHost {
  hostname: string;
  port: string; // "" for default port (80/443), or explicit numeric port
}

const HOST_FORBIDDEN_RE = /[\s/@\\?#\u0000-\u001F\u007F]/;

/**
 * Strictly parses an HTTP Host header without trusting X-Forwarded-Host (v1.2.1 I2).
 */
export function parseHostHeader(rawHost: string | undefined): ParsedHost | null {
  if (typeof rawHost !== "string" || rawHost.length === 0 || rawHost.length > 255) {
    return null;
  }
  if (HOST_FORBIDDEN_RE.test(rawHost)) {
    return null;
  }
  try {
    const parsed = new URL(`http://${rawHost}`);
    if (!parsed.hostname || parsed.username || parsed.password || parsed.pathname !== "/") {
      return null;
    }
    // Normalize default ports 80/443 to "" for TLS-terminating reverse proxies
    const normalizedPort =
      parsed.port === "" || parsed.port === "80" || parsed.port === "443" ? "" : parsed.port;
    return {
      hostname: parsed.hostname.toLowerCase(),
      port: normalizedPort,
    };
  } catch {
    return null;
  }
}

export interface ParsedOrigin {
  protocol: "http:" | "https:";
  hostname: string;
  port: string; // "" for default scheme port (80 for http, 443 for https), or explicit port
  exact: string;
}

export function parseOriginHeader(rawOrigin: string): ParsedOrigin | null {
  if (typeof rawOrigin !== "string" || rawOrigin.length === 0 || rawOrigin.length > 512) {
    return null;
  }
  if (rawOrigin === "null") {
    return null;
  }
  try {
    const u = new URL(rawOrigin);
    if (u.protocol !== "http:" && u.protocol !== "https:") {
      return null;
    }
    if (!u.hostname || u.username || u.password) {
      return null;
    }
    // Reject Origins carrying paths/queries/fragments (RFC 6454 origin is scheme://host[:port])
    if (u.pathname !== "/" || u.search !== "" || u.hash !== "") {
      return null;
    }
    // Reject non-default mismatches like http://example.com:443
    const rawPort = u.port; // URL API already normalizes http:80 and https:443 to ""
    return {
      protocol: u.protocol,
      hostname: u.hostname.toLowerCase(),
      port: rawPort,
      exact: `${u.protocol}//${u.hostname.toLowerCase()}${rawPort ? `:${rawPort}` : ""}`,
    };
  } catch {
    return null;
  }
}

/**
 * Validates WebSocket Upgrade Origin against request Host (compatible with TLS-terminating
 * Sandbox reverse proxy where browser sends https://... while Node receives plain HTTP).
 * - Never uses startsWith()
 * - Never blindly trusts X-Forwarded-Host
 * - Rejects malformed, "null", empty, or cross-origin Origin headers
 */
export function verifyWebSocketOrigin(
  req: http.IncomingMessage,
  extraAllowedOrigins: ReadonlySet<string>,
): { ok: true } | { ok: false; reason: string } {
  const parsedHost = parseHostHeader(req.headers.host);
  if (!parsedHost) {
    return { ok: false, reason: "INVALID_HOST_HEADER" };
  }

  const originHeader = req.headers.origin;
  if (originHeader === undefined) {
    // Non-browser WS clients (Node tests/CLI) omit Origin; Host was still strictly validated.
    return { ok: true };
  }

  const parsedOrigin = parseOriginHeader(originHeader);
  if (!parsedOrigin) {
    return { ok: false, reason: "MALFORMED_ORIGIN" };
  }

  if (extraAllowedOrigins.has(parsedOrigin.exact)) {
    return { ok: true };
  }

  // Exact hostname + normalized port comparison (compatible with TLS-terminated proxy)
  if (parsedOrigin.hostname === parsedHost.hostname && parsedOrigin.port === parsedHost.port) {
    return { ok: true };
  }

  return { ok: false, reason: "ORIGIN_MISMATCH" };
}

/**
 * Resolves a request pathname strictly inside staticRoot using realpath + path.relative
 * (blocks .., null bytes, and symlink escapes; never uses startsWith).
 */
export function resolveStaticFile(
  staticRoot: string,
  rawPathname: string,
): { ok: true; filePath: string } | { ok: false; status: number } {
  if (rawPathname.includes("\0") || rawPathname.includes("\\")) {
    return { ok: false, status: 400 };
  }
  let decoded: string;
  try {
    decoded = decodeURIComponent(rawPathname);
  } catch {
    return { ok: false, status: 400 };
  }
  if (decoded.includes("\0") || decoded.includes("\\")) {
    return { ok: false, status: 400 };
  }

  const segments = decoded.split("/");
  for (const seg of segments) {
    if (seg === "..") {
      return { ok: false, status: 403 };
    }
  }

  let realRoot: string;
  try {
    realRoot = fs.realpathSync(staticRoot);
  } catch {
    return { ok: false, status: 404 };
  }

  const relRequest = decoded === "/" ? "index.html" : decoded.replace(/^\/+/, "");
  const candidate = path.resolve(realRoot, relRequest);

  // Containment check before touching fs
  const preRel = path.relative(realRoot, candidate);
  if (preRel.startsWith("..") || path.isAbsolute(preRel)) {
    return { ok: false, status: 403 };
  }

  try {
    const stat = fs.statSync(candidate);
    if (!stat.isFile()) {
      return { ok: false, status: 404 };
    }
    const realTarget = fs.realpathSync(candidate);
    const postRel = path.relative(realRoot, realTarget);
    if (postRel.startsWith("..") || path.isAbsolute(postRel)) {
      return { ok: false, status: 403 };
    }
    return { ok: true, filePath: realTarget };
  } catch {
    return { ok: false, status: 404 };
  }
}

/**
 * Simple deterministic token bucket for per-socket rate limiting.
 */
export class TokenBucket {
  private tokens: number;
  private lastRefillMs: number;

  constructor(
    private readonly capacity: number,
    private readonly refillPerMs: number,
    nowMs = Date.now(),
  ) {
    this.tokens = capacity;
    this.lastRefillMs = nowMs;
  }

  consume(nowMs = Date.now(), cost = 1): boolean {
    if (nowMs > this.lastRefillMs) {
      const elapsed = nowMs - this.lastRefillMs;
      this.tokens = Math.min(this.capacity, this.tokens + elapsed * this.refillPerMs);
      this.lastRefillMs = nowMs;
    }
    if (this.tokens >= cost) {
      this.tokens -= cost;
      return true;
    }
    return false;
  }
}

/**
 * Rolling 1-second violation counter for disconnecting abusive flooding clients.
 */
export class ViolationWindow {
  private timestamps: number[] = [];

  record(nowMs: number): number {
    const cutoff = nowMs - 1000;
    while (this.timestamps.length > 0 && this.timestamps[0] < cutoff) {
      this.timestamps.shift();
    }
    this.timestamps.push(nowMs);
    return this.timestamps.length;
  }
}

export function parseEnvInt(
  name: string,
  defaultValue: number,
  min: number,
  max: number,
): number {
  const raw = process.env[name];
  if (raw === undefined || raw.trim() === "") {
    return defaultValue;
  }
  const n = Number(raw);
  if (!Number.isInteger(n) || n < min || n > max) {
    return defaultValue;
  }
  return n;
}
