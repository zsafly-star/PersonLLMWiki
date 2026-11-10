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

async function fetchJson(url: string, init?: RequestInit): Promise<any> {
  const resp = await fetch(url, init)
  if (!resp.ok) throw new Error(`[e2e] 请求失败 ${url}: HTTP ${resp.status}`)
  return await resp.json()
}

function assertPrefix(actual: string, prefix: string, label: string) {
  const a = path.normalize(actual)
  const p = path.normalize(prefix)
  if (!a.toLowerCase().startsWith(p.toLowerCase())) {
    throw new Error(
      `[e2e] 隔离断言失败：${label} 路径 "${a}" 不在 "<tmp>/resource"（${p}）内`,
    )
  }
}

async function assertTreeWithin(root: string, plwBase: string) {
  const resp = await fetchJson(`${plwBase}/api/article/tree`)
  const tree = resp?.data
  const walk = (nodes: any[]) => {
    for (const node of nodes ?? []) {
      assertPrefix(node.path, root, 'article/tree')
      if (Array.isArray(node.children)) walk(node.children)
    }
  }
  if (!Array.isArray(tree)) {
    throw new Error(`[e2e] /api/article/tree 返回异常：${JSON.stringify(resp)}`)
  }
  walk(tree)
}

async function assertWikiStats(plwBase: string) {
  const resp = await fetchJson(`${plwBase}/api/wiki/stats`)
  const stats = resp?.data
  if (stats?.db_pages !== 5 || stats?.pending_candidates !== 2) {
    throw new Error(
      `[e2e] 隔离断言失败：/api/wiki/stats 期望概念=5 候选=2，实际=${JSON.stringify(stats)}（若=313 说明污染真实库）`,
    )
  }
}

async function assertRoles(plwBase: string) {
  const resp = await fetchJson(`${plwBase}/api/traveler/roles`)
  const roles = resp?.data
  if (!Array.isArray(roles) || roles.length === 0) {
    throw new Error(
      `[e2e] 隔离断言失败：/api/traveler/roles 期望 >0（svc seed 播种），实际=${JSON.stringify(roles)}`,
    )
  }
}

async function assertMemory(plwBase: string) {
  const resp = await fetchJson(`${plwBase}/api/memory/list`)
  const items = resp?.data?.items
  if (!Array.isArray(items) || items.length !== 2) {
    throw new Error(
      `[e2e] 隔离断言失败：/api/memory/list 期望 items=2，实际=${JSON.stringify(resp?.data)}`,
    )
  }
}

async function assertTodos(plwBase: string) {
  const resp = await fetchJson(`${plwBase}/api/todos`)
  if (!Array.isArray(resp?.data) || resp.data.length !== 3) {
    throw new Error(
      `[e2e] 隔离断言失败：/api/todos 期望 3 条，实际=${JSON.stringify(resp?.data)}`,
    )
  }
}

async function assertAutomation(plwBase: string) {
  const resp = await fetchJson(`${plwBase}/api/automation/tasks`)
  if (!Array.isArray(resp?.data) || resp.data.length !== 2) {
    throw new Error(
      `[e2e] 隔离断言失败：/api/automation/tasks 期望 2 条，实际=${JSON.stringify(resp?.data)}`,
    )
  }
}

async function assertDemands(plwBase: string) {
  const resp = await fetchJson(`${plwBase}/api/traveler/demands`)
  const titles = (resp?.data ?? []).map((d: any) => d.title)
  for (const t of ['R2b 需求-A', 'R2b 需求-B']) {
    if (!titles.includes(t)) {
      throw new Error(
        `[e2e] 隔离断言失败：/api/traveler/demands 缺 "${t}"，实际=${JSON.stringify(titles)}`,
      )
    }
  }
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
  const resourceDir = path.join(tmpDir, 'resource')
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
    RESOURCE_BASE_PATH: resourceDir,
  })

  const state = { tmpDir, plwPid: plw.pid, svcPid: svc.pid }
  fs.writeFileSync(STATE_FILE, JSON.stringify(state))

  console.log('[e2e] 等待服务就绪...')
  await waitFor(`http://127.0.0.1:${SVC_PORT}/api`)
  await waitFor(`http://127.0.0.1:${PLW_PORT}/api`)

  // R1.1 fail-fast：工厂写文章前，先确认 article_path 落在 <tmp>/resource 内，
  // 不信任机器级 RESOURCE_BASE_PATH 环境变量。
  console.log('[e2e] 隔离断言：/api/article/init-paths ...')
  const initResp = await fetchJson(
    `http://127.0.0.1:${PLW_PORT}/api/article/init-paths`,
    { method: 'POST' },
  )
  assertPrefix(initResp?.data?.article_path, resourceDir, 'init-paths.article_path')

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
          PLW_DB_PATH: path.join(plwHome, '.personllmwiki', 'instance', 'sseditor.db'),
        },
        stdio: 'inherit',
      },
    )
    factory.on('exit', (code) =>
      code === 0 ? resolve() : reject(new Error(`factory exited ${code}`)),
    )
    factory.on('error', reject)
  })

  // R1.1 fail-fast：造数后递归校验整棵文章树，所有 path 必须落在 <tmp>/resource 内。
  console.log('[e2e] 隔离断言：/api/article/tree ...')
  await assertTreeWithin(resourceDir, `http://127.0.0.1:${PLW_PORT}`)

  // R2a A9 fail-fast：wiki stats 概念=5 候选=2（隔离，非真实库 313）。
  console.log('[e2e] 隔离断言：/api/wiki/stats ...')
  await assertWikiStats(`http://127.0.0.1:${PLW_PORT}`)

  // R2b fail-fast：角色（svc seed）/ 记忆 / 待办 / 自动化 / 需求 造数数量。
  console.log('[e2e] 隔离断言：roles / memory / todos / automation / demands ...')
  await assertRoles(`http://127.0.0.1:${PLW_PORT}`)
  await assertMemory(`http://127.0.0.1:${PLW_PORT}`)
  await assertTodos(`http://127.0.0.1:${PLW_PORT}`)
  await assertAutomation(`http://127.0.0.1:${PLW_PORT}`)
  await assertDemands(`http://127.0.0.1:${PLW_PORT}`)

  console.log('[e2e] 服务 + 造数完成，开始跑样例')
}
