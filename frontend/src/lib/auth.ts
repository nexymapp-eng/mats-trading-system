import { NextRequest, NextResponse } from 'next/server';

/**
 * Server-side dashboard session helpers (P0 security hardening).
 *
 * The operator signs in with the same MATS_API_KEY that the proxies use to
 * talk to the backend agents. The API key itself is NEVER stored in the
 * cookie — only an HMAC-style SHA-256 signature of `key:nonce`, so a stolen
 * cookie cannot be replayed as an API key anywhere else.
 *
 * Implemented with the Web Crypto API so the same module works both in
 * Next.js route handlers (Node runtime) and in middleware (Edge runtime).
 */

export const SESSION_COOKIE = 'mats_session';
const SESSION_TTL_SECONDS = 12 * 60 * 60; // 12 hours

function expectedKey(): string | null {
  // Server-only env var. Never use a NEXT_PUBLIC_ variable here — it would
  // be bundled into the browser bundle.
  return process.env.MATS_API_KEY ?? null;
}

async function sha256Hex(input: string): Promise<string> {
  const data = new TextEncoder().encode(input);
  const digest = await crypto.subtle.digest('SHA-256', data);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

/** Constant-time string comparison (no early exit on byte mismatch). */
export function constantTimeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export function isKeyConfigured(): boolean {
  return expectedKey() !== null;
}

/** Validate a password (the operator-entered API key) against MATS_API_KEY. */
export function verifyPassword(password: string): boolean {
  const expected = expectedKey();
  if (!expected) return false;
  return constantTimeEqual(password, expected);
}

/**
 * Build a signed session token of the form `nonce:signature`.
 * The signature is sha256(`${MATS_API_KEY}:${nonce}`).
 */
export async function createSessionToken(): Promise<string> {
  const apiKey = expectedKey();
  if (!apiKey) throw new Error('MATS_API_KEY is not configured');
  // Use crypto.getRandomValues for cryptographically secure nonce
  const randomBytes = new Uint8Array(18);
  crypto.getRandomValues(randomBytes);
  const nonce = Array.from(randomBytes, (b) => b.toString(16).padStart(2, '0')).join('');
  const signature = await sha256Hex(`${apiKey}:${nonce}`);
  return `${nonce}:${signature}`;
}

/**
 * Validate a session token value (of the form `nonce:signature`) against
 * the configured MATS_API_KEY.
 */
export async function isSessionTokenValid(
  token: string | null | undefined
): Promise<boolean> {
  const apiKey = expectedKey();
  if (!apiKey) return false;
  if (!token) return false;

  const separator = token.indexOf(':');
  if (separator <= 0) return false;
  const nonce = token.slice(0, separator);
  const signature = token.slice(separator + 1);

  const expected = await sha256Hex(`${apiKey}:${nonce}`);
  return constantTimeEqual(signature, expected);
}

/** Validate the session cookie on an incoming request. */
export async function isAuthenticated(request: NextRequest): Promise<boolean> {
  return isSessionTokenValid(request.cookies.get(SESSION_COOKIE)?.value);
}

export function setSessionCookie(response: NextResponse, token: string): void {
  response.cookies.set(SESSION_COOKIE, token, {
    httpOnly: true,
    secure: process.env.NODE_ENV === 'production',
    sameSite: 'strict',
    path: '/',
    maxAge: SESSION_TTL_SECONDS,
  });
}

export function clearSessionCookie(response: NextResponse): void {
  response.cookies.set(SESSION_COOKIE, '', {
    httpOnly: true,
    secure: process.env.NODE_ENV === 'production',
    sameSite: 'strict',
    path: '/',
    expires: new Date(0),
  });
}

export function unauthorizedResponse(): NextResponse {
  return NextResponse.json(
    { detail: 'Unauthorized: please sign in to the dashboard' },
    { status: 401 }
  );
}

export function notConfiguredResponse(): NextResponse {
  return NextResponse.json(
    { detail: 'Server not configured: MATS_API_KEY is not set on the dashboard' },
    { status: 503 }
  );
}
