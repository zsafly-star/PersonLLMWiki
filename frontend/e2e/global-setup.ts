import { spawn, type ChildProcess } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { PLW_PORT, SVC_PORT } from '../playwright.config'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(__dirname, '..', '..')

const STATE_FILE = path.join(__dirname, '.e2e-state.json')

function waitFor(url: string, timeoutMs = 60_000): Promise<void> {
  const deadline = Date.now() + timeoutMs
  return new Promise((resolve, reject) => {
    const tick = () => {
      fetch(url)
        .then((r) => {
          if (r.ok) return resolve()
          if (Date.now() > deadline) return reject(new Error(`timeout ${url}`))
          setTimeout(tick, 500)
        })
        .catch(() => {
          if (Date.now() > deadline) return reject(new Error(`timeout ${url}`))
          setTimeout(tick, 500)
        })
    }
    tick()
  })
}

function spawnServer(
  cmd: string,
  args: string[],
  cwd: string,
  env: Record<string, string>,
): ChildProcess {
  const child = spawn(cmd, args, {
    cwd,
    env: { ...process.env, ...env },
    stdio: ['ignore', 'pipe', 'pipe'],
    shell: false,
  })
  child.stdout?.on('data', () => {})
  child.stderr?.on('data', () => {})
  child.on('error', (err) => {
    console.error(`[e2e] 启动失败 ${cmd} ${args.join(' ')}: ${err.message}`)
  })
  return child
}

export default async function globalSetup() {
  const python = process.env.PYTHON || 'python'
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'plw-r0-e2e-'))
  const svcHome = path.join(tmpDir, '.traveler')
  const plwHome = path.join(tmpDir, 'plw')
  const workspace = path.join(tmpDir, 'workspace')
  fs.mkdirSync(svcHome, { recursive: true })
  fs.mkdirSync(plwHome, { recursive: true })
  fs.mkdirSync(workspace, { recursive: true })

  const svc = spawnServer(python, ['app.py'], path.join(REPO_ROOT, 'traveler-svc'), {
    TRAVELER_SVC_HOME: svcHome,
    TRAVELER_SVC_PORT: String(SVC_PORT),
    TRAVELER_SVC_HOST: '127.0.0.1',
  })

  const plw = spawnServer(python, ['app.py'], path.join(REPO_ROOT, 'src'), {
    USERPROFILE: plwHome,
    PORT: String(PLW_PORT),
    FLASK_HOST: '127.0.0.1',
    TRAVELER_SVC_URL: `http://127.0.0.1:${SVC_PORT}`,
  })

  const state = { tmpDir, plwPid: plw.pid, svcPid: svc.pid }
  fs.writeFileSync(STATE_FILE, JSON.stringify(state))

  console.log('[e2e] 等待服务就绪...')
  await waitFor(`http://127.0.0.1:${SVC_PORT}/api`)
  await waitFor(`http://127.0.0.1:${PLW_PORT}/api`)

  console.log('[e2e] 造数（数据工厂）...')
  await new Promise<void>((resolve, reject) => {
    const factory = spawn(
      python,
      [path.join(REPO_ROOT, 'frontend', 'e2e', 'factory.py')],
      {
        cwd: REPO_ROOT,
        env: {
          ...process.env,
          TRAVELER_SVC_HOME: svcHome,
          TRAVELER_SVC_URL: `http://127.0.0.1:${SVC_PORT}`,
          PLW_URL: `http://127.0.0.1:${PLW_PORT}`,
          FACTORY_WORKSPACE: workspace,
        },
        stdio: 'inherit',
      },
    )
    factory.on('exit', (code) =>
      code === 0 ? resolve() : reject(new Error(`factory exited ${code}`)),
    )
    factory.on('error', reject)
  })

  console.log('[e2e] 服务 + 造数完成，开始跑样例')
}
