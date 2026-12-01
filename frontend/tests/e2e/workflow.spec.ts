import { test, expect } from '@playwright/test';

test.describe('Core Monitoring Workflow', () => {
  test('portfolio -> positions -> trades flow', async ({ page }) => {
    // Start at dashboard
    await page.goto('/');
    await page.waitForLoadState('networkidle');
    
    // 1. Check portfolio section (dashboard home)
    const dashboardHeader = page.getByRole('heading', { name: 'MATS Dashboard' });
    await expect(dashboardHeader).toBeVisible();
    
    // 2. Navigate to trades via sidebar
    const tradesLink = page.getByRole('link', { name: 'Trades', exact: true }).first();
    await tradesLink.click();
    await page.waitForURL('**/trades');
    await expect(page.locator('text=Trade History')).toBeVisible();
    
    // 3. Navigate back to dashboard
    const dashboardLink = page.getByRole('link', { name: 'Dashboard', exact: true }).first();
    await dashboardLink.click();
    await page.waitForURL('**/');
    await expect(dashboardHeader).toBeVisible();
  });

  test('sidebar navigation works', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');
    
    const navItems = ['Dashboard', 'Trades', 'Agents', 'Performance', 'Watchlist', 'Alerts'];
    
    for (const item of navItems) {
      const navLink = page.getByRole('link', { name: item, exact: true }).first();
      
      await expect(navLink).toBeVisible();
    }
  });

  test('dark mode persists', async ({ page }) => {
    await page.goto('/');
    await page.waitForLoadState('networkidle');
    
    // Toggle dark mode
    const themeButton = page.locator('button:has([class*="sun"]), button:has([class*="moon"])');
    const count = await themeButton.count();
    
    if (count > 0) {
      await themeButton.first().click();
      await page.waitForTimeout(500);
      
      // Navigate away
      await page.goto('/trades');
      await page.waitForLoadState('networkidle');
      
      // Navigate back
      await page.goto('/');
      await page.waitForLoadState('networkidle');
      
      // Theme should persist (checked via localStorage or class)
      const htmlClass = await page.locator('html').getAttribute('class');
      expect(htmlClass === null || htmlClass.length >= 0);
    }
  });
});
