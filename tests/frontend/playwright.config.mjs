import { mkdirSync, mkdtempSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const backendRoot = fileURLToPath(new URL('../../', import.meta.url))
export const frontendRoot = resolve(process.env.AUTOFIX_FRONTEND_ROOT ?? resolve(backendRoot, '../gitlab-autofix-frontend'))
export const frontendRequire = createRequire(resolve(frontendRoot, 'package.json'))
const { defineConfig, devices } = frontendRequire('@playwright/test')
mkdirSync('/tmp/opencode', { recursive: true, mode: 0o700 })

export default defineConfig({
  testDir: fileURLToPath(new URL('./', import.meta.url)),
  testMatch: 'authenticated.spec.mjs',
  outputDir: mkdtempSync('/tmp/opencode/frontend-authenticated-results-'),
  workers: 1,
  fullyParallel: false,
  timeout: 60000,
  expect: { timeout: 7000 },
  reporter: 'list',
  use: {
    baseURL: 'http://localhost:5173',
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
    trace: 'off',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'desktop-light', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1000 }, colorScheme: 'light' } },
    { name: 'mobile-dark', use: { ...devices['Desktop Chrome'], viewport: { width: 390, height: 844 }, colorScheme: 'dark', isMobile: true, hasTouch: true } },
  ],
})
