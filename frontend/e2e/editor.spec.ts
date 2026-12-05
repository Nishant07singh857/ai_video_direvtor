import { test, expect } from '@playwright/test';

test.describe('AI Video Director - Editor & Operations', () => {
  test('projects list page loads cleanly', async ({ page }) => {
    await page.goto('/projects');
    await expect(page).toHaveTitle(/AI Video Director|Projects/i);
    await expect(page.locator('body')).toBeVisible();
  });

  test('login and register auth pages render interactive forms without JS errors', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    const loginResp = await page.goto('/login');
    expect(loginResp?.status()).toBeLessThan(500);
    await expect(page.locator('input[type="email"], input[name="email"]').first()).toBeVisible();
    await expect(page.locator('input[type="password"]').first()).toBeVisible();
    await expect(page.locator('button[type="submit"]').first()).toBeVisible();

    const regResp = await page.goto('/register');
    expect(regResp?.status()).toBeLessThan(500);
    await expect(page.locator('input[type="email"], input[name="email"]').first()).toBeVisible();
    await expect(page.locator('input[type="password"]').first()).toBeVisible();

    expect(errors.filter((e) => !e.includes('hydration'))).toHaveLength(0);
  });

  test('home page redirects or loads without server error', async ({ page }) => {
    const response = await page.goto('/');
    expect(response?.status()).toBeLessThan(500);
  });

  test('admin operations console displays Wave 14 governance sections without runtime errors', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    const adminResp = await page.goto('/admin');
    expect(adminResp?.status()).toBeLessThan(500);
    await expect(page.getByText('System Monitoring, Backups & Governance')).toBeVisible();
    await expect(page.getByText('Hardware Encoders & Recovery')).toBeVisible();
    await expect(page.getByText('AI Structural Benchmark Suite')).toBeVisible();
    await expect(page.getByText('Isolated Celery Worker Queues')).toBeVisible();
    await expect(page.getByText('Scalability Benchmark (Up to 250 Clips)')).toBeVisible();
    await expect(page.getByRole('button', { name: /Run Eval Suite/i })).toBeVisible();
    await expect(page.getByRole('button', { name: /Run Benchmark/i })).toBeVisible();

    expect(errors.filter((e) => !e.includes('hydration'))).toHaveLength(0);
  });
});
