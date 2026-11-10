import { defineConfig } from '@playwright/test'

// R0 骨架 e2e：global-setup 起 PLW + traveler-svc（临时 HOME）→ 造数 → 跑 3 样例。
// 端口写死，避免与日常开发端口（5000/8091）冲突。
export const PLW_PORT = 18180
export const SVC_PORT = 18195

export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  globalSetup: './e2e/global-setup.ts',
  globalTeardown: './e2e/global-teardown.ts',
  use: {
    baseURL: `http://127.0.0.1:${PLW_PORT}`,
    // 用系统 Edge（ui_smoke 同款），避免下载 Playwright 自带 Chromium
    channel: 'msedge',
    headless: true,
    viewport: { width: 1280, height: 800 },
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  reporter: [['list']],
  outputDir: './e2e/test-results',
})
