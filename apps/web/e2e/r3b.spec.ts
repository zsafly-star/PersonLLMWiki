import { expect, test, type Page } from '@playwright/test'

// v1.7.0 R3b · 工单写操作 + 会话事件流轮询（判据 A0-A16，§16.5）。
// 依赖 §16.3.5 工厂：待启动 / 执行中 / 待人工（有选项）/ 待人工（无选项）/ 已收口。

async function ticketIdByTitle(page: Page, title: string): Promise<string> {
  const resp = await (await page.request.get('/api/traveler/tickets?limit=200')).json()
  const items = resp.data.items as { id: string; title: string }[]
  const t = items.find((i) => i.title === title)
  expect(t, `找不到工单「${title}」`).toBeTruthy()
  return t!.id
}

test('A16 · 看板无「新建工单」入口', async ({ page }) => {
  await page.goto('/app/run')
  await expect(page.getByTestId('run-list')).toBeVisible()
  await expect(page.getByText('新建工单')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /新建工单|创建工单/ })).toHaveCount(0)
})

test('A1 · 顶栏动作按 stage 收敛', async ({ page }) => {
  // queued：开始执行 + 取消，无「继续」
  const queuedId = await ticketIdByTitle(page, 'R3b 待启动')
  await page.goto(`/app/run?ticket=${encodeURIComponent(queuedId)}`)
  await expect(page.getByTestId('run-action-start')).toBeVisible()
  await expect(page.getByTestId('run-action-cancel')).toBeVisible()
  await expect(page.getByTestId('run-action-resume')).toHaveCount(0)

  // person_answer（无选项）：判定横幅，无「开始执行」
  const humanId = await ticketIdByTitle(page, 'R3b 待人工（无选项）')
  await page.goto(`/app/run?ticket=${encodeURIComponent(humanId)}`)
  await expect(page.getByTestId('run-awaiting-banner')).toBeVisible()
  await expect(page.getByTestId('run-action-start')).toHaveCount(0)

  // working：取消在，无「开始执行/继续」
  const workId = await ticketIdByTitle(page, 'R3b 执行中')
  await page.goto(`/app/run?ticket=${encodeURIComponent(workId)}`)
  await expect(page.getByTestId('run-action-cancel')).toBeVisible()
  await expect(page.getByTestId('run-action-start')).toHaveCount(0)
  await expect(page.getByTestId('run-action-resume')).toHaveCount(0)
})

test('A9 · 深链直达详情（刷新后仍在同一工单）', async ({ page }) => {
  const closedId = await ticketIdByTitle(page, 'R3b 已收口')
  await page.goto(`/app/run?ticket=${encodeURIComponent(closedId)}`)
  await expect(page.getByTestId('run-detail-title')).toHaveText('R3b 已收口')
  await page.reload()
  await expect(page.getByTestId('run-detail-title')).toHaveText('R3b 已收口')
})

test('A6 · 会话事件流：进入会话轮询增量渲染 text/tool 事件', async ({ page }) => {
  const id = await ticketIdByTitle(page, 'R3b 执行中')
  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)

  await page.getByTestId('run-chat-csR3BEXEC').click()
  await expect(page.getByTestId('run-events-panel')).toBeVisible()

  // 工厂直插的 3 条事件：text(role:user) + tool_call + tool_result
  await expect(page.getByTestId('run-events')).toContainText('执行 制作')
  await expect(page.getByTestId('run-events')).toContainText('edit_file')
  await expect(page.locator('[data-testid^="run-event-"]')).toHaveCount(3)
})

test('A8a · 轮询退避封顶 8s + 离开后 3s 停止', async ({ page }) => {
  const id = await ticketIdByTitle(page, 'R3b 执行中')
  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)

  const stamps: number[] = []
  page.on('request', (req) => {
    if (req.url().includes('/events')) stamps.push(Date.now())
  })

  await page.getByTestId('run-chat-csR3BEXEC').click()
  await expect(page.getByTestId('run-events')).toBeVisible()

  // 2s → 4s → 8s 封顶；等待约 15s 应出现 ≥4 次请求，最大间隔 ≥6s
  await page.waitForTimeout(15000)
  expect(stamps.length).toBeGreaterThanOrEqual(4)
  const intervals = stamps.slice(1).map((t, i) => t - stamps[i])
  expect(Math.max(...intervals)).toBeGreaterThanOrEqual(6000)

  // 离开详情页 → 3s 内不得再有 /events
  const before = stamps.length
  await page.getByTestId('run-back').click()
  await expect(page.getByTestId('run-title')).toBeVisible()
  await page.waitForTimeout(3000)
  expect(stamps.length).toBe(before)
})

test('A8b · 页面隐藏即暂停、回前台立即恢复', async ({ page }) => {
  const id = await ticketIdByTitle(page, 'R3b 执行中')
  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)

  const stamps: number[] = []
  page.on('request', (req) => {
    if (req.url().includes('/events')) stamps.push(Date.now())
  })

  await page.getByTestId('run-chat-csR3BEXEC').click()
  await expect(page.getByTestId('run-events')).toBeVisible()
  await page.waitForTimeout(2500)
  const before = stamps.length
  expect(before).toBeGreaterThanOrEqual(1)

  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', {
      get: () => 'hidden',
      configurable: true,
    })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await page.waitForTimeout(3000)
  expect(stamps.length).toBe(before)

  await page.evaluate(() => {
    Object.defineProperty(document, 'visibilityState', {
      get: () => 'visible',
      configurable: true,
    })
    document.dispatchEvent(new Event('visibilitychange'))
  })
  await page.waitForTimeout(2500)
  expect(stamps.length).toBeGreaterThan(before)
})

test('A2 · start 错误路径：DSH_NOT_AVAILABLE，且不发起多余写请求', async ({ page }) => {
  const id = await ticketIdByTitle(page, 'R3b 待启动')
  const posts: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().includes('/api/traveler/')) {
      posts.push(req.url())
    }
  })

  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)
  await page.getByTestId('run-action-start').click()

  await expect(page.getByTestId('run-action-error')).toContainText('DSH_NOT_AVAILABLE')

  const starts = posts.filter((u) => u.includes('/start'))
  expect(starts).toHaveLength(1)
  expect(posts).toHaveLength(1)
})

test('A5a · decide 退回缺 reason → REASON_REQUIRED（本地校验，不发请求）', async ({ page }) => {
  const id = await ticketIdByTitle(page, 'R3b 待人工（无选项）')
  const decidePosts: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().includes('/decide')) {
      decidePosts.push(req.url())
    }
  })

  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)
  await expect(page.getByTestId('run-awaiting-banner')).toBeVisible()
  await expect(page.getByTestId('run-awaiting-question')).toContainText('是否继续推进')

  await page.getByTestId('run-awaiting-fail').click()
  await page.getByTestId('run-fail-submit').click()

  await expect(page.getByText(/REASON_REQUIRED/)).toBeVisible()
  expect(decidePosts).toHaveLength(0)
})

test('A5b · decide 通过 → 工单推进（判定横幅消失）', async ({ page }) => {
  const id = await ticketIdByTitle(page, 'R3b 待人工（无选项）')
  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)
  await expect(page.getByTestId('run-awaiting-banner')).toBeVisible()

  await page.getByTestId('run-awaiting-pass').click()
  await expect(page.getByTestId('run-awaiting-banner')).toHaveCount(0)
})

test('A5c · decide 选项一键判定（options 非空）→ 工单推进', async ({ page }) => {
  const id = await ticketIdByTitle(page, 'R3b 待人工')
  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)
  await expect(page.getByTestId('run-awaiting-banner')).toBeVisible()
  await expect(page.getByTestId('run-awaiting-option-0')).toHaveText('保留')
  await expect(page.getByTestId('run-awaiting-option-1')).toHaveText('删除')

  await page.getByTestId('run-awaiting-option-0').click()
  await expect(page.getByTestId('run-awaiting-banner')).toHaveCount(0)
})

test('A7 · 续话：POST /message 后事件流出现 role:user 新事件', async ({ page }) => {
  const id = await ticketIdByTitle(page, 'R3b 执行中')
  const posts: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().includes('/message')) {
      posts.push(req.url())
    }
  })

  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)
  await page.getByTestId('run-chat-csR3BEXEC').click()
  await expect(page.getByTestId('run-events')).toContainText('执行 制作')

  await page.getByTestId('run-composer-input').fill('追加一条指令')
  await page.getByTestId('run-composer-send').click()

  // 写后复核：事件流在 5s 内读到新的 role:user 事件
  await expect(page.getByTestId('run-events')).toContainText('追加一条指令', {
    timeout: 5000,
  })
  expect(posts).toHaveLength(1)
})

test('A4 · skip 需理由：空理由报 SKIP_REASON_REQUIRED，填理由后出现「免除」flag', async ({
  page,
}) => {
  const id = await ticketIdByTitle(page, 'R3b 执行中')
  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)

  await page.getByTestId('run-skip').click()
  await expect(page.getByTestId('run-skip-reason')).toBeVisible()

  // 空理由 → 后端 SKIP_REASON_REQUIRED（对话框内显示）
  await page.getByTestId('run-skip-submit').click()
  await expect(page.getByText(/SKIP_REASON_REQUIRED/)).toBeVisible()

  // 填理由 → 成功，工序轨道出现「免除」flag
  await page.getByTestId('run-skip-reason').fill('跳过该工序')
  await page.getByTestId('run-skip-submit').click()
  await expect(page.getByTestId('run-track-flag').filter({ hasText: '免除' })).toBeVisible()
})

test('A3 · cancel 成功路径：确认后 stage=closed，取消按钮消失', async ({ page }) => {
  const id = await ticketIdByTitle(page, '工单-A（R0 造数）')
  await page.goto(`/app/run?ticket=${encodeURIComponent(id)}`)
  await expect(page.getByTestId('run-action-cancel')).toBeVisible()

  await page.getByTestId('run-action-cancel').click()
  await page.getByRole('button', { name: '确认' }).click()

  await expect(page.getByTestId('run-action-cancel')).toHaveCount(0)
  await expect(page.getByText('已取消')).toBeVisible()
})
