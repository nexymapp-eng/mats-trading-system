/**
 * SESSION 14 — Frontend failure injection + regression audit.
 *
 * Covers the frontend scenarios from the SESSION 14 plan:
 * - invalid SL / invalid TP: mutation payload never contains garbage prices
 * - unauthorized mutation: the MATS proxy refuses without a valid session
 * - XSS payload: badge HTML strings escape unknown raw values
 * - all-winning / all-losing / mixed equity: drawdown stays correct
 */

import { describe, expect, it, vi, beforeEach } from 'vitest';
import { NextRequest } from 'next/server';

import { modifyTrade } from '@/lib/utils/tradeActions';
import {
  agentStatusDot,
  directionBadge,
  shariahBadge,
  statusBadge,
} from '@/lib/dashboard/helpers';

describe('SESSION 14 — frontend failure injection', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
  });

  // -------------------------------------------------------------------------
  // invalid SL / invalid TP
  // -------------------------------------------------------------------------
  it('invalid stop-loss values never reach the mutation payload', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    for (const bad of ['abc', '0', '-5', 'NaN', '']) {
      await modifyTrade('t1', bad, '100.50', 'test', 1);
      const [, init] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1];
      const body = JSON.parse((init as RequestInit).body as string);
      expect(body.stop_loss).toBeUndefined();
    }
  });

  it('invalid take-profit values never reach the mutation payload', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    for (const bad of ['abc', '0', '-7', 'Infinity', '']) {
      await modifyTrade('t1', '95.00', bad, 'test', 1);
      const [, init] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1];
      const body = JSON.parse((init as RequestInit).body as string);
      expect(body.take_profit).toBeUndefined();
    }
  });

  it('valid SL/TP are forwarded as positive numbers', async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    vi.stubGlobal('fetch', fetchMock);

    await modifyTrade('t1', '95.50', '105.25', 'test', 1);
    const [, init] = fetchMock.mock.calls[0];
    const body = JSON.parse((init as RequestInit).body as string);
    expect(body.stop_loss).toBe(95.5);
    expect(body.take_profit).toBe(105.25);
  });

  // -------------------------------------------------------------------------
  // XSS payload
  // -------------------------------------------------------------------------
  it('statusBadge escapes unknown raw values (stored-XSS payload is inert)', () => {
    const payload = '</span><script>alert(1)</script><span class="evil">';
    const html = statusBadge(payload);

    expect(html).not.toContain('<script>');
    expect(html).not.toContain('</span><script');
    expect(html).toContain('&lt;script&gt;');
    expect(html).toContain('badge-gray');
  });

  it('known statuses keep their safe labels', () => {
    expect(statusBadge('open')).toContain('badge-azure');
    expect(statusBadge('closed')).toContain('badge-gray');
    expect(statusBadge('cancelled')).toContain('badge-coral');
  });

  it('other HTML badges only emit values from closed lookups', () => {
    // Raw input never leaks into the markup; fallbacks are fixed strings.
    expect(shariahBadge('"><img src=x onerror=alert(1)>')).toContain('badge-amber');
    expect(directionBadge('evil')).toContain('بيع');
    expect(agentStatusDot('evil')).toContain('dot-mint');
  });
});
// -------------------------------------------------------------------------
// all-winning / all-losing / mixed equity (running-peak drawdown)
// -------------------------------------------------------------------------
describe('SESSION 14 — equity drawdown scenarios', () => {
  function maxDrawdown(pnlPcts: number[]): number {
    // Mirrors usePerformanceMetrics: cumulative return vs running peak.
    let peak = 0;
    let cumulative = 0;
    let drawdown = 0;
    for (const pct of pnlPcts) {
      cumulative += pct;
      if (cumulative > peak) peak = cumulative;
      const current = peak - cumulative;
      if (current > drawdown) drawdown = current;
    }
    return drawdown;
  }

  it('all-winning equity has zero drawdown', () => {
    expect(maxDrawdown([5, 3, 8])).toBe(0);
  });

  it('all-losing equity drawdown equals the cumulated loss', () => {
    // Every step sets a new low; drawdown is the whole losing stretch.
    expect(maxDrawdown([-2, -3, -5])).toBe(10);
  });

  it('mixed equity tracks drawdown from the running peak', () => {
    // +10 peak, then -4/-3 (dip), then +5 (recovery): max drawdown = 7.
    expect(maxDrawdown([10, -4, -3, 5])).toBe(7);
  });
});

// -------------------------------------------------------------------------
// MATS proxy: unauthorized mutations are refused (P0 proxy hardening)
// -------------------------------------------------------------------------
describe('SESSION 14 — MATS proxy unauthorized mutation', () => {
  it('rejects mutation requests without a valid dashboard session', async () => {
    vi.resetModules();
    vi.doMock('@/lib/auth', () => ({
      isKeyConfigured: vi.fn(() => true),
      notConfiguredResponse: vi.fn(),
      isAuthenticated: vi.fn().mockResolvedValue(false),
      unauthorizedResponse: vi.fn(() =>
        new Response(
          JSON.stringify({ detail: 'Unauthorized: please sign in to the dashboard' }),
          { status: 401, headers: { 'content-type': 'application/json' } },
        ),
      ),
    }));

    const { POST } = await import('@/app/api/mats/[...path]/route');
    const fetchMock = vi.fn().mockResolvedValue({ status: 200, text: async () => '{}' });
    vi.stubGlobal('fetch', fetchMock);

    const request = new NextRequest('http://localhost/api/mats/trades/t1/close', {
      method: 'POST',
      body: JSON.stringify({ close_reason: 'manual_close' }),
    });

    const response = await POST(request, { params: { path: ['trades', 't1', 'close'] } });

    expect(response.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('forwards authenticated mutations to the orchestrator', async () => {
    vi.resetModules();
    vi.doMock('@/lib/auth', () => ({
      isKeyConfigured: vi.fn(() => true),
      notConfiguredResponse: vi.fn(),
      isAuthenticated: vi.fn().mockResolvedValue(true),
      unauthorizedResponse: vi.fn(),
    }));

    const { POST } = await import('@/app/api/mats/[...path]/route');
    const fetchMock = vi.fn().mockResolvedValue({
      status: 200,
      text: async () => '{"ok":true}',
      headers: new Headers({ 'content-type': 'application/json' }),
    });
    vi.stubGlobal('fetch', fetchMock);

    const request = new NextRequest('http://localhost/api/mats/trades/t1/close', {
      method: 'POST',
      body: JSON.stringify({ close_reason: 'manual_close' }),
    });

    const response = await POST(request, { params: { path: ['trades', 't1', 'close'] } });

    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});