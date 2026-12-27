import { defineConfig } from '@playwright/test'

const baseURL = 'http://127.0.0.1:8767'

export default defineConfig({
  testDir: './tests',
  use: { baseURL, viewport: { width: 1440, height: 900 }, locale: 'zh-CN' },
  webServer: {
    command: 'python3 -m coi_blueprint.server --port 8767',
    cwd: '..',
    url: baseURL + '/health',
  },
})
