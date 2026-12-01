import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createSessionToken } from '@/lib/auth';

describe('session nonce generation', () => {
  beforeEach(() => {
    vi.stubEnv('MATS_API_KEY', 'test-key');
  });

  it('uses Web Crypto randomness and produces distinct nonces', async () => {
    const getRandomValues = vi.spyOn(crypto, 'getRandomValues');

    const first = await createSessionToken();
    const second = await createSessionToken();

    expect(getRandomValues).toHaveBeenCalled();
    expect(first.split(':')[0]).toHaveLength(36);
    expect(second.split(':')[0]).toHaveLength(36);
    expect(first.split(':')[0]).not.toBe(second.split(':')[0]);
  });
});
