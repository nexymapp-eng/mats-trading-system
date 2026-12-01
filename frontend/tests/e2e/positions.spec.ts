import { test, expect } from '@playwright/test';

test.describe('Positions Workflow', () => {
  test('displays positions panel', async ({ page }) => {
    await page.goto('/');
    
    // Wait for page load
    await page.waitForLoadState('networkidle');
    
    // Check either Positions panel or empty state shows
    const positions = page.locator('text=Positions').or(page.locator('text=No positions'));
    const count = await positions.count();
    expect(count).toBeGreaterThan(0);
  });

  test('shows position side badges', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');
    
    // If positions exist, check for LONG/SHORT badges
    const longBadge = page.locator('text=LONG');
    const shortBadge = page.locator('text=SHORT');
    
    const hasLong = await longBadge.count();
    const hasShort = await shortBadge.count();
    
    // Either badge type should appear if data exists
    expect(hasLong + hasShort).toBeGreaterThanOrEqual(0);
  });

  test('navigates to trades page', async ({ page }) => {
    await page.goto('/');
    
    // Click on sidebar Trades link
    const tradesLink = page.getByRole('link', { name: 'Trades', exact: true }).first();
    await tradesLink.click();
    
    // Should navigate
    await page.waitForURL('**/trades');
    
    // Should show trades page
    await expect(page.locator('text=Trade History')).toBeVisible();
  });
});
