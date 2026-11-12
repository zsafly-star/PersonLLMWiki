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
  // 构建产物交给 Flask 静态托管（apps/plw/static/dist/，见 apps/plw/modules/spa/routes.py）
  base: '/static/dist/',
  build: {
    outDir: path.resolve(dirname, '../apps/plw/static/dist'),
    emptyOutDir: true,
  },
  // 开发期把 /api 代理到 PLW 后端，避免 npm run dev 下前端打空（v1.7.0 R1 §11.5）
  server: {
    // 显式绑 IPv4 回环：默认 host=localhost 在 Windows 上只绑 ::1，
    // 会让 A11 的 http://127.0.0.1:5173/api/articles 被拒绝连接。
    host: '127.0.0.1',
    proxy: {
      '/api': process.env.PLOW_API || 'http://127.0.0.1:5000',
    },
  },
})
