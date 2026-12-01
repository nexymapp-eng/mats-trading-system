import { NextRequest, NextResponse } from 'next/server';
import {
  isAuthenticated,
  isKeyConfigured,
  notConfiguredResponse,
  unauthorizedResponse,
} from '@/lib/auth';

export const dynamic = 'force-dynamic';

const JSON_HEADERS = ['content-type', 'accept'];

// Server-only: a NEXT_PUBLIC_* fallback would be compiled into the browser
// bundle and is meaningless inside a route handler anyway. Docker sets
// ORCHESTRATOR_URL (compose network); local runs default to 127.0.0.1.
function getOrchestratorUrl(): string {
  return (process.env.ORCHESTRATOR_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
}

// Server-only: this key must never be exposed to the browser bundle.
// Never fall back to a NEXT_PUBLIC_ variable here.
function getApiKey(): string | null {
  return process.env.MATS_API_KEY || null;
}

async function proxyRequest(
  request: NextRequest,
  { params }: { params: { path: string[] } }
) {
  // P0: unauthenticated proxy would let any visitor drive the orchestrator
  // (manual trades, closes, scans, retention deletes). Require a valid
  // dashboard session before forwarding anything.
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

  const targetUrl = new URL(`${getOrchestratorUrl()}/${path}`);
  targetUrl.search = request.nextUrl.search;

  const headers = new Headers();
  for (const headerName of JSON_HEADERS) {
    const headerValue = request.headers.get(headerName);
    if (headerValue) {
      headers.set(headerName, headerValue);
    }
  }

  const apiKey = getApiKey();
  if (apiKey) {
    headers.set('X-API-Key', apiKey);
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
    const contentType = upstream.headers.get('content-type');
    const responseHeaders = new Headers();

    if (contentType) {
      responseHeaders.set('content-type', contentType);
    }

    return new NextResponse(await upstream.text(), {
      status: upstream.status,
      headers: responseHeaders,
    });
  } catch (error) {
    const message =
      error instanceof Error ? error.message : 'Failed to reach orchestrator';
    return NextResponse.json(
      { detail: `Proxy request failed: ${message}` },
      { status: 502 }
    );
  }
}

export { proxyRequest as GET };
export { proxyRequest as POST };
export { proxyRequest as PATCH };
export { proxyRequest as DELETE };
