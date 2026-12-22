import { expect, test } from '@playwright/test'

const R2_CONCEPTS = ['R2 概念-A', 'R2 概念-B', 'R2 概念-C', 'R2 概念-D', 'R2 概念-E']
const R2_FEATURE = '这是 R2 知识库造数特征串'

test('A1 · 统计卡：概念=5、候选=2（来自 /api/wiki/stats）', async ({ page }) => {
  await page.goto('/app/wiki')
  await expect(page.getByTestId('wiki-stat-concepts')).toHaveText('5')
  await expect(page.getByTestId('wiki-stat-candidates')).toHaveText('2')
})

test('A2 · 列表 5 个概念 + 搜索「概念-C」只剩 1 条', async ({ page }) => {
  await page.goto('/app/wiki')
  const list = page.getByTestId('wiki-list')
  for (const title of R2_CONCEPTS) {
    await expect(list.getByText(title)).toBeVisible()
  }

  await page.getByTestId('wiki-search').fill('概念-C')
  await expect(list.getByText('R2 概念-C')).toBeVisible()
  await expect(list.getByRole('button')).toHaveCount(1)
})

test('A3 · 详情：markdown + 特征串 + 溯源 + links 跳转', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-list').getByText('R2 概念-A').click()

  await expect(page.getByTestId('wiki-detail-title')).toHaveText('R2 概念-A')
  await expect(page.getByTestId('wiki-prose')).toContainText(R2_FEATURE)
  // O21：详情标题不重复——正文首个 h1 已剥离，标题只留卡片头一处
  await expect(page.getByTestId('wiki-prose').locator('h1')).toHaveCount(0)
  await expect(page.getByTestId('wiki-prose').locator('p').first()).toBeVisible()

  await expect(page.getByTestId('wiki-sources')).toContainText('来源文章-甲')

  await page.getByTestId('wiki-link-r2-concept-b').click()
  await expect(page.getByTestId('wiki-detail-title')).toHaveText('R2 概念-B')
})

test('A4 · 深链：/app/wiki?slug=r2-concept-c 直达详情', async ({ page }) => {
  await page.goto('/app/wiki?slug=r2-concept-c')
  await expect(page.getByTestId('wiki-detail-title')).toHaveText('R2 概念-C')
  await expect(page.getByTestId('wiki-prose')).toContainText(R2_FEATURE)
})

test('星链图 · 5 节点 + 4 边', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-tab-graph').click()
  const svg = page.getByTestId('wiki-graph')
  await expect(svg).toBeVisible()
  // 每个节点有两个 circle（命中区 + 可见圆），所以按节点组计数
  await expect(svg.locator('[data-testid^="graph-node-"]')).toHaveCount(5)
  await expect(svg.locator('line')).toHaveCount(4)
})

test('A24 · 统计卡可点开：磁盘文件 → 对账弹窗（仅库 / 仅文件）', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-stat-local-card').click()
  const dlg = page.getByTestId('wiki-reconcile-dialog')
  await expect(dlg).toBeVisible()
  await expect(dlg.getByTestId('wiki-reconcile-db-only')).toBeVisible()
  await expect(dlg.getByTestId('wiki-reconcile-file-only')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dlg).toHaveCount(0)
})

test('A25 · 库内概念卡 → 切回已收录；候选清空后 tab 收起', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-tab-candidates').click()
  await page.getByTestId('wiki-stat-concepts-card').click()
  await expect(page.getByTestId('wiki-tab-approved')).toHaveAttribute('data-state', 'active')
})

test('A5 · 审批通过：候选 2→1，统计卡同步', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-tab-candidates').click()
  await expect(page.getByTestId('wiki-candidates').getByRole('button', { name: '通过' })).toHaveCount(2)

  await page.getByTestId('wiki-approve-r2-candidate-1').click()

  await expect(page.getByTestId('wiki-candidate-r2-candidate-1')).toHaveCount(0)
  await expect(page.getByTestId('wiki-candidate-r2-candidate-2')).toBeVisible()
  await expect(page.getByTestId('wiki-stat-candidates')).toHaveText('1')

  const resp = await (await page.request.get('/api/wiki/candidates')).json()
  expect(resp.data.map((c: { title: string }) => c.title)).toEqual(['R2 候选-2'])
})

test('A6 · 审批拒绝：候选清空，统计卡归零', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-tab-candidates').click()
  await page.getByTestId('wiki-reject-r2-candidate-2').click()

  await expect(page.getByTestId('wiki-candidates-empty')).toBeVisible()
  await expect(page.getByTestId('wiki-stat-candidates')).toHaveText('0')
  // P3b：候选清空后 tab 收起（入口不该长期占位）
  await expect(page.getByTestId('wiki-tab-candidates')).toHaveCount(0)

  const resp = await (await page.request.get('/api/wiki/candidates')).json()
  expect(resp.data).toEqual([])
})

test('A7 · 编译不真跑：只弹窗，全程无 /api/wiki/compile 请求', async ({ page }) => {
  const compileRequests: string[] = []
  page.on('request', (req) => {
    if (req.url().includes('/api/wiki/compile')) compileRequests.push(req.url())
  })

  await page.goto('/app/wiki')
  // v1.9.0 P3d：编译入口从"概念列表底部"移到「来源」tab（编译的输入就是文章源）
  await page.getByTestId('wiki-tab-sources').click()
  await page.getByTestId('wiki-compile-run').click()
  await expect(page.getByTestId('wiki-compile-dialog')).toBeVisible()
  await expect(page.getByTestId('wiki-compile-dialog')).toContainText('LLM 配额')

  expect(compileRequests).toEqual([])
})
