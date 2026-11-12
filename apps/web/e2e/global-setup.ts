import { spawn, type ChildProcess } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { PLW_PORT, SVC_PORT } from '../playwright.config'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = path.resolve(__dirname, '..', '..', '..')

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

async function assertR3bTickets(plwBase: string) {
  // §16.3.5 A0：四类工单各 ≥1 且 执行中 chats 非空（fail-fast，别在空数据上"通过"）
  const resp = await fetchJson(`${plwBase}/api/traveler/tickets?limit=200`)
  const items = (resp?.data?.items ?? []) as Array<{
    id: string
    title: string
    stage: string
  }>
  const byTitle = new Map(items.map((t) => [t.title, t] as const))

  const expectStages: Record<string, string[]> = {
    'R3b 待启动': ['queued'],
    'R3b 执行中': ['working', 'idle'],
    'R3b 待人工': ['person_answer'],
    'R3b 待人工（无选项）': ['person_answer'],
    'R3b 已收口': ['closed'],
  }
  for (const [title, stages] of Object.entries(expectStages)) {
    const t = byTitle.get(title)
    if (!t) {
      throw new Error(
        `[e2e] 隔离断言失败：R3b 造数缺工单 "${title}"，现有=${JSON.stringify([...byTitle.keys()])}`,
      )
    }
    if (!stages.includes(t.stage)) {
      throw new Error(
        `[e2e] 隔离断言失败：R3b 工单 "${title}" stage=${t.stage}，期望 ${stages.join('/')}`,
      )
    }
  }

  const exec = byTitle.get('R3b 执行中')!
  const execDetail = await fetchJson(`${plwBase}/api/traveler/tickets/${exec.id}`)
  const chats = execDetail?.data?.chats ?? []
  if (!Array.isArray(chats) || chats.length === 0) {
    throw new Error(
      `[e2e] 隔离断言失败：R3b 执行中 工单 chats 为空，期望 ≥1`,
    )
  }

  const human = byTitle.get('R3b 待人工')!
  const humanDetail = await fetchJson(`${plwBase}/api/traveler/tickets/${human.id}`)
  const awaiting = humanDetail?.data?.awaiting_human
  if (!awaiting || typeof awaiting.question !== 'string' || !Array.isArray(awaiting.options) || awaiting.options.length === 0) {
    throw new Error(
      `[e2e] 隔离断言失败：R3b 待人工 工单 awaiting_human 缺 question/options，实际=${JSON.stringify(awaiting)}`,
    )
  }

  // A5 需要 options 为空的 person_answer（走「通过/退回」而非逐项一键判定）
  const humanEmpty = byTitle.get('R3b 待人工（无选项）')!
  const humanEmptyDetail = await fetchJson(`${plwBase}/api/traveler/tickets/${humanEmpty.id}`)
  const awaitingEmpty = humanEmptyDetail?.data?.awaiting_human
  if (!awaitingEmpty || typeof awaitingEmpty.question !== 'string' || !Array.isArray(awaitingEmpty.options) || awaitingEmpty.options.length !== 0) {
    throw new Error(
      `[e2e] 隔离断言失败：R3b 待人工（无选项） awaiting_human.options 应为空数组，实际=${JSON.stringify(awaitingEmpty)}`,
    )
  }
}

async function assertR4aChats(plwBase: string) {
  // §17.7 A0：四条会话存在；正常有 final（≥4 事件）、回退无 final 有 verdict_raw、运行中 status=running
  for (const id of ['csR4A_R2', 'csR4A_R1', 'csR4A_FB', 'csR4A_RUN']) {
    const resp = await fetchJson(`${plwBase}/api/traveler/chat/${id}`)
    if (!resp?.data?.id) {
      throw new Error(`[e2e] 隔离断言失败：R4a 会话 ${id} 不存在`)
    }
  }

  const mainEvents = await fetchJson(`${plwBase}/api/traveler/chats/csR4A_R2/events?limit=100`)
  const mainEvs = mainEvents?.data ?? []
  if (!Array.isArray(mainEvs) || mainEvs.length < 4 || !mainEvs.some((e: any) => e.type === 'final')) {
    throw new Error(
      `[e2e] 隔离断言失败：R4a 正常会话 csR4A_R2 事件应 ≥4 且含 final，实际=${JSON.stringify(mainEvs)}`,
    )
  }

  const fallback = await fetchJson(`${plwBase}/api/traveler/chat/csR4A_FB`)
  const fbEvents = await fetchJson(`${plwBase}/api/traveler/chats/csR4A_FB/events?limit=100`)
  const fbEvs = fbEvents?.data ?? []
  if (!fallback?.data?.verdict_raw || (Array.isArray(fbEvs) && fbEvs.some((e: any) => e.type === 'final'))) {
    throw new Error(
      `[e2e] 隔离断言失败：R4a 回退会话 csR4A_FB 应无 final 且有 verdict_raw`,
    )
  }

  const running = await fetchJson(`${plwBase}/api/traveler/chat/csR4A_RUN`)
  if (running?.data?.status !== 'running') {
    throw new Error(
      `[e2e] 隔离断言失败：R4a 运行中会话 csR4A_RUN status 应为 running，实际=${running?.data?.status}`,
    )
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

  const svc = spawnServer(python, ['app.py'], path.join(REPO_ROOT, 'apps', 'traveler-svc'), {
    TRAVELER_SVC_HOME: svcHome,
    TRAVELER_SVC_PORT: String(SVC_PORT),
    TRAVELER_SVC_HOST: '127.0.0.1',
  })

  const plw = spawnServer(python, ['app.py'], path.join(REPO_ROOT, 'apps', 'plw'), {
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
      [path.join(REPO_ROOT, 'apps', 'web', 'e2e', 'factory.py')],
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

  // R3b §16.3.5 A0 fail-fast：四类工单（待启动/执行中/待人工/已收口）各 ≥1 且执行中 chats 非空
  console.log('[e2e] 隔离断言：R3b 四类工单 ...')
  await assertR3bTickets(`http://127.0.0.1:${PLW_PORT}`)

  // R4a §17.7 A0 fail-fast：四条会话存在（正常有 final / 回退无 final 有 verdict_raw / 运行中）
  console.log('[e2e] 隔离断言：R4a 四条会话 ...')
  await assertR4aChats(`http://127.0.0.1:${PLW_PORT}`)

  console.log('[e2e] 服务 + 造数完成，开始跑样例')
}
