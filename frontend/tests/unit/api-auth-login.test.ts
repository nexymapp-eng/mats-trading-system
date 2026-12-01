import { NextRequest } from 'next/server';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/auth', () => ({
  createSessionToken: vi.fn().mockResolvedValue('session-token'),
  isKeyConfigured: vi.fn().mockReturnValue(true),
  notConfiguredResponse: vi.fn(),
  setSessionCookie: vi.fn(),
  verifyPassword: vi.fn((password: string) => password === 'correct-key'),
}));

import { POST } from '@/app/api/auth/login/route';

function request(password: string, ip = '127.0.0.1'): NextRequest {
  return new NextRequest('http://localhost/api/auth/login', {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-real-ip': ip },
    body: JSON.stringify({ password }),
  });
}

describe('POST /api/auth/login', () => {
  beforeEach(() => {
    vi.unstubAllEnvs();
  });

  it('limits repeated failed attempts per client', async () => {
    vi.stubEnv('LOGIN_RATE_LIMIT_MAX_ATTEMPTS', '2');
    vi.stubEnv('LOGIN_RATE_LIMIT_WINDOW_SECONDS', '60');
    vi.stubEnv('LOGIN_RATE_LIMIT_TRUST_PROXY_HEADERS', 'true');

    expect((await POST(request('wrong'))).status).toBe(401);
    expect((await POST(request('wrong'))).status).toBe(401);

    const response = await POST(request('wrong'));
    expect(response.status).toBe(429);
    expect(response.headers.get('retry-after')).toBeTruthy();
  });

  it('clears failed attempts after a successful login', async () => {
    vi.stubEnv('LOGIN_RATE_LIMIT_MAX_ATTEMPTS', '2');
    vi.stubEnv('LOGIN_RATE_LIMIT_TRUST_PROXY_HEADERS', 'true');

    expect((await POST(request('wrong', '127.0.0.0.2'))).status).toBe(401);
    expect((await POST(request('correct-key', '127.0.0.0.2'))).status).toBe(200);
    expect((await POST(request('wrong', '127.0.0.0.2'))).status).toBe(401);
  });
});
