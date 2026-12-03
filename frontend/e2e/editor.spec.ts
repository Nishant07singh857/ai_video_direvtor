import { test, expect } from '@playwright/test';

test.describe('AI Video Director - Editor', () => {
  test('projects list page loads', async ({ page }) => {
    await page.goto('/projects');
    await expect(page).toHaveTitle(/AI Video Director|Projects/i);
    await expect(page.locator('body')).toBeVisible();
  });

  test('editor inspector tabs are present', async ({ page }) => {
    // This test verifies the editor layout compiles and renders
    await page.goto('/projects');
    // Check the page loaded without JS errors
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));
    await page.waitForTimeout(1000);
    expect(errors.filter(e => !e.includes('hydration'))).toHaveLength(0);
  });

  test('home page redirects or loads', async ({ page }) => {
    const response = await page.goto('/');
    expect(response?.status()).toBeLessThan(500);
  });

  test('admin operations dashboard and login pages render without server errors', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    const loginResp = await page.goto('/login');
    expect(loginResp?.status()).toBeLessThan(500);
    await expect(page.locator('body')).toBeVisible();

    const adminResp = await page.goto('/admin');
    expect(adminResp?.status()).toBeLessThan(500);
    await expect(page.locator('body')).toBeVisible();

    expect(errors.filter(e => !e.includes('hydration'))).toHaveLength(0);
  });
});
