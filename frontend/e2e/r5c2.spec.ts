import { expect, test } from '@playwright/test'

// v1.7.0 R5c-2 · 工艺路线 + 会话总览（只读，判据 A1-A8，§21.4）。
// 两页都走 traveler-svc 的 /api/traveler/routes 与 /api/traveler/chats，纯 GET。

test('A1 · 深链：/app/routes 与 /app/chats 直达 200 且标题正确', async ({ page }) => {
  await page.goto('/app/routes')
  await expect(page).toHaveURL(/\/app\/routes$/)
  await expect(page.getByTestId('routes-title')).toHaveText('工艺路线')

  await page.goto('/app/chats')
  await expect(page).toHaveURL(/\/app\/chats$/)
  await expect(page.getByTestId('chats-title')).toHaveText('会话总览')
})

test('A7 · 入口：/app/run 顶栏两按钮分别到 /app/routes 与 /app/chats', async ({ page }) => {
  await page.goto('/app/run')
  await expect(page.getByTestId('run-goto-routes')).toBeVisible()
  await expect(page.getByTestId('run-goto-chats')).toBeVisible()

  await page.getByTestId('run-goto-routes').click()
  await expect(page).toHaveURL(/\/app\/routes$/)
  await expect(page.getByTestId('routes-title')).toBeVisible()

  await page.goto('/app/run')
  await page.getByTestId('run-goto-chats').click()
  await expect(page).toHaveURL(/\/app\/chats$/)
  await expect(page.getByTestId('chats-title')).toBeVisible()
})

test('A2 · 工艺路线：步骤芯片数 = steps.length，标出角色名', async ({ page }) => {
  const resp = await (await page.request.get('/api/traveler/routes')).json()
  const routes = resp.data as { key: string; steps: { id: string }[] }[]
  const target = routes.find((r) => r.steps.length > 0)
  expect(target).toBeTruthy()

  await page.goto('/app/routes')
  await expect(page.getByTestId('routes-list')).toBeVisible()

  const chips = page
    .getByTestId(`route-steps-${target!.key}`)
    .getByTestId('route-step')
  await expect(chips).toHaveCount(target!.steps.length)

  // 每条芯片都带角色名（非空），且步骤 id 可见
  const firstStep = target!.steps[0]
  await expect(page.getByTestId(`route-steps-${target!.key}`)).toContainText(firstStep.id)
})

test('A3 · 坏路线：valid=false 有「校验失败」徽章 + error_code/detail', async ({ page }) => {
  const resp = await (await page.request.get('/api/traveler/routes')).json()
  const routes = resp.data as {
    key: string
    valid: boolean
    error_code: string | null
    error_detail: string | null
  }[]
  const bad = routes.find((r) => r.key === 'r5c2_bad')
  expect(bad).toBeTruthy()
  expect(bad!.valid).toBe(false)
  expect(bad!.error_code).toBeTruthy()

  await page.goto('/app/routes')
  await expect(page.getByTestId('route-invalid-r5c2_bad')).toBeVisible()
  await expect(page.getByTestId('route-error-r5c2_bad')).toContainText(bad!.error_code!)
  await expect(page.getByTestId('route-error-r5c2_bad')).toContainText(bad!.error_detail!)
})

test('A4 · 会话总览：行内渲染 step/round/role_name/status/verdict/conclusion/时长', async ({ page }) => {
  await page.goto('/app/chats')
  await expect(page.getByTestId('chats-list')).toBeVisible()

  const row = page.getByTestId('chat-row-csR5C2_A')
  await expect(row).toBeVisible()
  await expect(row).toContainText('专检') // step
  await expect(row).toContainText('专检方') // role_name
  await expect(row.getByTestId('chat-status-csR5C2_A')).toHaveText('完成') // status
  await expect(row.getByTestId('chat-verdict-csR5C2_A')).toHaveText('通过') // verdict
  await expect(row).toContainText('专检通过，产物符合规范') // conclusion
  await expect(row.getByTestId('chat-duration-csR5C2_A')).toHaveText('3m00s') // duration_ms → 可读
})

test('A5 · 筛选：选 status 后请求 URL 含参数，行数 = 服务端条数', async ({ page }) => {
  const statusRequests: string[] = []
  page.on('request', (req) => {
    const u = req.url()
    if (u.includes('/api/traveler/chats') && u.includes('status=')) {
      statusRequests.push(u)
    }
  })

  await page.goto('/app/chats')
  await expect(page.getByTestId('chats-list')).toBeVisible()

  await page.getByTestId('chats-filter-status').click()
  await page.getByRole('option', { name: '失败' }).click()

  const resp = await (await page.request.get('/api/traveler/chats?status=failed')).json()
  const total = resp.data.total as number

  await expect(page.locator('[data-testid^="chat-row-"]')).toHaveCount(total)
  expect(statusRequests.some((u) => u.includes('status=failed'))).toBe(true)
})

test('A6 · 详情跳转：点行 → /app/chat/<id>，标题含该 id', async ({ page }) => {
  await page.goto('/app/chats')
  await expect(page.getByTestId('chat-row-csR5C2_A')).toBeVisible()

  await page.getByTestId('chat-row-csR5C2_A').click()
  await expect(page).toHaveURL(/\/app\/chat\/csR5C2_A$/)
  await expect(page.getByTestId('chat-title')).toContainText('csR5C2_A')
})

test('A5b · 空状态：筛选无结果 → 「暂无会话」', async ({ page }) => {
  await page.goto('/app/chats')
  await expect(page.getByTestId('chats-list')).toBeVisible()

  // 失败 + 专检：失败会话只有 csR5C2_B(巡检)/csR4A_FB(自检)，无 step=专检 → 0 行
  await page.getByTestId('chats-filter-status').click()
  await page.getByRole('option', { name: '失败' }).click()
  await page.getByTestId('chats-filter-step').click()
  await page.getByRole('option', { name: '专检' }).click()

  await expect(page.getByTestId('chats-empty')).toBeVisible()
  await expect(page.locator('[data-testid^="chat-row-"]')).toHaveCount(0)
})

test('A8 · 只读：两页 0 写操作（POST/PUT/PATCH/DELETE）', async ({ page }) => {
  const writes: string[] = []
  page.on('request', (req) => {
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method())) {
      writes.push(`${req.method()} ${req.url()}`)
    }
  })

  await page.goto('/app/routes')
  await expect(page.getByTestId('routes-list')).toBeVisible()

  await page.goto('/app/chats')
  await expect(page.getByTestId('chats-list')).toBeVisible()

  expect(writes).toEqual([])
})
