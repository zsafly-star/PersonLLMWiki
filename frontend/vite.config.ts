import path from 'node:path'
import { fileURLToPath } from 'node:url'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

const dirname = path.dirname(fileURLToPath(import.meta.url))

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      '@': path.resolve(dirname, './src'),
    },
  },
  // 构建产物交给 Flask 静态托管（src/static/dist/，见 src/modules/spa/routes.py）
  base: '/static/dist/',
  build: {
    outDir: path.resolve(dirname, '../src/static/dist'),
    emptyOutDir: true,
  },
})
