import { defineConfig } from '@playwright/test'
import path from 'node:path'
import { logPath, repositoryRoot, workspaceDir } from './playwright.paths'

const python = process.env.E2E_PYTHON || path.join(repositoryRoot, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
const fixture = path.join(repositoryRoot, 'packages/engine/tests/ui_fixture_server.py')

export function fixtureServer(port: number) {
  return {
    command: `"${python}" "${fixture}" --port ${port}`,
    cwd: workspaceDir,
    url: `http://127.0.0.1:${port}/health`,
    reuseExistingServer: false,
    timeout: 30_000,
  }
}

export default defineConfig({
  testDir: './tests',
  timeout: 90_000,
  workers: 1,
  fullyParallel: false,
  outputDir: logPath('e2e-results'),
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:18004',
    viewport: { width: 1366, height: 960 },
    channel: process.platform === 'win32' ? 'msedge' : undefined,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  webServer: [
    fixtureServer(18003),
    {
      command: 'npm run dev -- --host 127.0.0.1 --port 18004 --strictPort',
      cwd: workspaceDir,
      env: { AI_GROUP_E2E: '1' },
      url: 'http://127.0.0.1:18004',
      reuseExistingServer: false,
      timeout: 30_000,
    },
  ],
})
