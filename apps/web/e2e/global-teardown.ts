import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const STATE_FILE = path.join(__dirname, '.e2e-state.json')

export default async function globalTeardown() {
  if (!fs.existsSync(STATE_FILE)) return
  const state = JSON.parse(fs.readFileSync(STATE_FILE, 'utf-8')) as {
    plwPid?: number
    tmpDir?: string
  }

  if (state.plwPid) {
    try {
      process.kill(state.plwPid)
    } catch {
      /* 已退出 */
    }
  }

  // 清理临时 HOME（保留失败现场则注释掉；R0 默认清理）
  if (state.tmpDir) {
    try {
      fs.rmSync(state.tmpDir, { recursive: true, force: true })
    } catch {
      /* 忽略 */
    }
  }
  try {
    fs.rmSync(STATE_FILE, { force: true })
  } catch {
    /* 忽略 */
  }
}
