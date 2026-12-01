import { NextRequest, NextResponse } from 'next/server';
import {
  createSessionToken,
  isKeyConfigured,
  notConfiguredResponse,
  setSessionCookie,
  verifyPassword,
} from '@/lib/auth';

export const dynamic = 'force-dynamic';

const failedAttempts = new Map<string, number[]>();
const DEFAULT_MAX_ATTEMPTS = 5;
const DEFAULT_WINDOW_SECONDS = 300;

function envNumber(name: string, fallback: number): number {
  const value = Number.parseInt(process.env[name] ?? '', 10);
  return Number.isFinite(value) && value > 0 ? value : fallback;
}

function clientKey(request: NextRequest): string {
  if (process.env.LOGIN_RATE_LIMIT_TRUST_PROXY_HEADERS === 'true') {
    return request.headers.get('x-real-ip') ?? request.ip ?? 'unknown';
  }
  return request.ip ?? 'unknown';
}

function getRecentAttempts(key: string, now: number, windowMs: number): number[] {
  const recent = (failedAttempts.get(key) ?? []).filter((timestamp) => now - timestamp < windowMs);
  if (recent.length === 0) {
    failedAttempts.delete(key);
    return [];
  }
  failedAttempts.set(key, recent);
  return recent;
}

function recordFailedAttempt(key: string, now: number, windowMs: number): number[] {
  const recent = getRecentAttempts(key, now, windowMs);
  recent.push(now);
  failedAttempts.set(key, recent);
  return recent;
}

export async function POST(request: NextRequest) {
  if (!isKeyConfigured()) {
    return notConfiguredResponse();
  }

  const maxAttempts = envNumber('LOGIN_RATE_LIMIT_MAX_ATTEMPTS', DEFAULT_MAX_ATTEMPTS);
  const windowSeconds = envNumber('LOGIN_RATE_LIMIT_WINDOW_SECONDS', DEFAULT_WINDOW_SECONDS);
  const now = Date.now();
  const key = clientKey(request);
  const recentAttempts = getRecentAttempts(key, now, windowSeconds * 1000);
  if (recentAttempts.length >= maxAttempts) {
    const retryAfter = Math.max(1, Math.ceil((recentAttempts[0] + windowSeconds * 1000 - now) / 1000));
    return NextResponse.json(
      { detail: 'Too many login attempts' },
      { status: 429, headers: { 'Retry-After': String(retryAfter) } }
    );
  }

  let body: { password?: unknown };
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ detail: 'Invalid request body' }, { status: 400 });
  }

  const password = typeof body.password === 'string' ? body.password : '';
  if (!verifyPassword(password)) {
    recordFailedAttempt(key, now, windowSeconds * 1000);
    return NextResponse.json({ detail: 'Invalid credentials' }, { status: 401 });
  }

  failedAttempts.delete(key);
  const token = await createSessionToken();
  const response = NextResponse.json({ success: true });
  setSessionCookie(response, token);
  return response;
}
