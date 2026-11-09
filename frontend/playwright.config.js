import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  timeout: 30000,
  expect: { timeout: 10000 },
  fullyParallel: false,
  retries: 0,
  use: {
    // Point at a deployed instance with PLAYWRIGHT_BASE_URL=https://host.
    baseURL: process.env.PLAYWRIGHT_BASE_URL || 'http://localhost:3000',
    ignoreHTTPSErrors: true,
    screenshot: 'only-on-failure',
    trace: 'off',
    video: 'off',
  },
  projects: [
    { name: 'chromium', use: { browserName: 'chromium' } },
  ],

  // Start the app if nothing is already serving it. Without this the suite
  // failed with ECONNREFUSED against a stopped app, which reads like a broken
  // test rather than "you forgot to start the server". Skipped when
  // PLAYWRIGHT_BASE_URL points at a deployed instance.
  webServer: process.env.PLAYWRIGHT_BASE_URL
    ? undefined
    : {
        command: 'npm run dev',
        url: 'http://localhost:3000',
        reuseExistingServer: true,
        timeout: 180_000,
      },
});
