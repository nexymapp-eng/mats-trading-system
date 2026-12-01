import { NextRequest, NextResponse } from 'next/server';
import {
  isAuthenticated,
  isKeyConfigured,
  notConfiguredResponse,
  unauthorizedResponse,
} from '@/lib/auth';

export const dynamic = 'force-dynamic';

// Server-only: a NEXT_PUBLIC_* fallback would be compiled into the browser
// bundle and is meaningless inside a route handler anyway. Docker sets
// BROKER_URL (compose network); local runs default to 127.0.0.1.
function getBrokerUrl(): string {
  return (process.env.BROKER_URL || 'http://127.0.0.1:8006').replace(/\/$/, '');
}

async function proxyRequest(
  request: NextRequest,
  { params }: { params: { path: string[] } }
) {
  // P0: this proxy reaches the live-order endpoint of the broker agent.
  // Only an authenticated dashboard session may use it.
  if (!isKeyConfigured()) {
    return notConfiguredResponse();
  }
  if (!(await isAuthenticated(request))) {
    return unauthorizedResponse();
  }

  const path = params.path?.join('/');
  if (!path) {
    return NextResponse.json({ detail: 'Missing proxy path' }, { status: 400 });
  }

  const targetUrl = new URL(`${getBrokerUrl()}/${path}`);
  targetUrl.search = request.nextUrl.search;

  const headers: Record<string, string> = {
    'content-type': 'application/json',
  };
  // Server-only key: the broker agent requires X-API-Key auth.
  const apiKey = process.env.MATS_API_KEY;
  if (apiKey) {
    headers['X-API-Key'] = apiKey;
  }

  const init: RequestInit = {
    method: request.method,
    headers,
    cache: 'no-store',
  };

  if (request.method !== 'GET' && request.method !== 'HEAD') {
    init.body = await request.text();
  }

  try {
    const upstream = await fetch(targetUrl, init);
    const body = await upstream.text();
    return new NextResponse(body, {
      status: upstream.status,
      headers: { 'content-type': 'application/json' },
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Broker agent unreachable';
    return NextResponse.json({ detail: `Broker proxy failed: ${message}` }, { status: 502 });
  }
}

export { proxyRequest as GET };
export { proxyRequest as POST };
export { proxyRequest as DELETE };
