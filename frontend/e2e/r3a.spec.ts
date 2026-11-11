import { expect, test } from '@playwright/test'

// v1.7.0 R3a · 只读工单看板 + 详情（判据 A1-A6/A9，§15.5）。写操作在 R3b 才接入。

test('A1 · 看板：工单出现，每行带标题与阶段徽章', async ({ page }) => {
  await page.goto('/app/run')
  await expect(page.getByTestId('run-list')).toBeVisible()

  // 3 条 R0 + 5 条 R3b + 1 条 R4a（§16.3.5 / §17.7 工厂扩展）
  const rows = page.locator('[data-testid^="ticket-"]')
  await expect(rows).toHaveCount(9)

  for (const title of [
    '工单-A（R0 造数）',
    '工单-B（R0 造数）',
    '工单-C（R0 造数）',
    'R3b 待启动',
    'R3b 执行中',
    'R3b 待人工',
    'R3b 待人工（无选项）',
    'R3b 已收口',
    'R4a 会话详情',
  ]) {
    await expect(page.getByTestId('run-list')).toContainText(title)
  }
  await expect(page.getByTestId('run-list')).toContainText('排队中')
})

test('A2 · 阶段芯片：点「排队中」过滤后行数 = 服务端 ?stage=queued 条数', async ({ page }) => {
  await page.goto('/app/run')

  const resp = await (await page.request.get('/api/traveler/tickets?stage=queued')).json()
  const queuedCount = resp.data.items.length as number

  await page.getByTestId('run-chip-queued').click()
  await expect(page.locator('[data-testid^="ticket-"]')).toHaveCount(queuedCount)
})

test('A6 · 空状态：过滤到造数不含的阶段 → 「暂无工单」', async ({ page }) => {
  await page.goto('/app/run')
  await page.getByTestId('run-chip-person_blocked').click()
  await expect(page.getByTestId('run-empty')).toBeVisible()
  await expect(page.locator('[data-testid^="ticket-"]')).toHaveCount(0)
})

test('A3/A5 · 详情：工序轨道节点数 = plan_path 长度，字段渲染', async ({ page }) => {
  const resp = await (await page.request.get('/api/traveler/tickets?limit=200')).json()
  const items = resp.data.items as { id: string; stage: string }[]
  const queued = items.find((i) => i.stage === 'queued')
  expect(queued).toBeTruthy()

  await page.goto(`/app/run?ticket=${encodeURIComponent(queued!.id)}`)
  await expect(page.getByTestId('run-detail-title')).toBeVisible()
  await expect(page.getByTestId('run-detail-title')).not.toHaveText('')

  // 阶段徽章（排队中）+ 路线 + 当前工序（§15.4 详情字段）
  await expect(page.getByText('路线 bugfix_v5')).toBeVisible()
  await expect(page.getByText('当前工序', { exact: false })).toBeVisible()
  await expect(page.getByText('排队中')).toBeVisible()

  // bugfix_v5 的 plan_path = [提出, 制作, 自检, 专检, 收口] → 5 个节点
  await expect(page.locator('[data-testid="run-track-node"]')).toHaveCount(5)
})

test('A4/A9 · 已收口工单无写按钮 + 深链刷新恢复同一工单', async ({ page }) => {
  const writes: string[] = []
  page.on('request', (req) => {
    if (
      ['POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method()) &&
      req.url().includes('/api/traveler/')
    ) {
      writes.push(`${req.method()} ${req.url()}`)
    }
  })

  const resp = await (await page.request.get('/api/traveler/tickets?limit=200')).json()
  const items = resp.data.items as { id: string; stage: string }[]
  const closed = items.find((i) => i.stage === 'closed')
  expect(closed).toBeTruthy()

  await page.goto(`/app/run?ticket=${encodeURIComponent(closed!.id)}`)
  await expect(page.getByTestId('run-detail-title')).toBeVisible()

  // 已收口工单：无任何写操作按钮（启动/继续/取消/免除/判定）
  await expect(
    page.getByRole('button', { name: /开始执行|继续|取消|免除|通过|退回/ }),
  ).toHaveCount(0)

  // 深链：刷新后仍是同一工单详情
  await page.reload()
  await expect(page.getByTestId('run-detail-title')).toBeVisible()
  await expect(page.getByText('路线 bugfix_v5')).toBeVisible()

  expect(writes).toEqual([])
})
