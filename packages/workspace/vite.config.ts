import { fileURLToPath, URL } from 'node:url'
import { readFileSync } from 'node:fs'

import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const { version } = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as { version: string }

export default defineConfig({
  define: { __APP_VERSION__: JSON.stringify(version) },
  build: { license: { fileName: 'licenses/dependencies.txt' } },
  plugins: [
    vue(),
    {
      name: 'workspace-asset-licenses',
      apply: 'build',
      generateBundle() {
        const licenses = {
          'orb.txt': './src/components/ui/orb/LICENSE',
          'geist.txt': './node_modules/@fontsource-variable/geist/LICENSE',
          'noto-sans-sc.txt': './node_modules/@fontsource-variable/noto-sans-sc/LICENSE',
        }
        for (const [name, file] of Object.entries(licenses)) {
          this.emitFile({
            type: 'asset', fileName: 'licenses/' + name,
            source: readFileSync(new URL(file, import.meta.url), 'utf8'),
          })
        }
      },
    },
  ],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    },
  },
  server: {
    host: '127.0.0.1',
    forwardConsole: { unhandledErrors: false },
    // A test worker and its dynamic imports must see one instance of each store.
    ...(process.env.AI_GROUP_E2E === '1' ? { hmr: false as const, watch: null } : {}),
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})
