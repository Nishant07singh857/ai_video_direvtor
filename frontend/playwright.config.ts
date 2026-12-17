import { defineConfig, devices } from '@playwright/test';

// Configured bases (no hardcoded backend host in specs):
//   PW_BASE_URL       frontend origin (default http://localhost:3000)
//   E2E_API_BASE_URL  backend API base incl. /api/v1; forwarded to the dev
//                     server as NEXT_PUBLIC_API_URL and read by the spec.
const baseURL = process.env.PW_BASE_URL ?? 'http://localhost:3000';
const apiBaseURL = process.env.E2E_API_BASE_URL ?? process.env.NEXT_PUBLIC_API_URL;

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: 1,
  timeout: 60_000,
  reporter: 'list',
  use: {
    baseURL,
    trace: 'on-first-retry',
  },
  projects: [
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        ...(process.env.PW_CHANNEL ? { channel: process.env.PW_CHANNEL as any } : {}),
      },
    },
  ],
  webServer: {
    command: process.env.PW_USE_START === 'true' ? 'npm run start' : 'npm run dev',
    url: baseURL,
    reuseExistingServer: !process.env.CI,
    timeout: 120 * 1000,
    ...(apiBaseURL ? { env: { NEXT_PUBLIC_API_URL: apiBaseURL } } : {}),
  },
});
