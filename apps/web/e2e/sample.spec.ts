import { expect, test } from '@playwright/test'

// v1.7.0 R1 竖切 e2e；v2.1 起左栏直挂知识五项 + 「共享」入口（去掉三区导航）。
const R1_ARTICLES = ['R1 文章-A', 'R1 文章-B', 'R1 文章-C']
// 左栏菜单（顺序固定：知识五项 + 共享）
const NAV_LABELS = ['文章', '图片', '知识库', '素材', 'Memory', '共享']

test('A1 · 左栏直挂知识五项 + 共享入口；知识页无选项卡条', async ({ page }) => {
  await page.goto('/app')
  await expect(page.getByTestId('shell')).toBeVisible()

  const labels = await page
    .getByTestId('nav')
    .getByRole('link')
    .allTextContents()
  expect(labels).toHaveLength(6)
  expect(labels).toEqual(NAV_LABELS)

  // 默认落在 /article → 知识页无选项卡条（子页已直挂左栏）
  await expect(page.getByTestId('tabbar')).toHaveCount(0)

  // 设置（底栏，独立于左栏主菜单）
  await expect(page.getByRole('link', { name: '设置' })).toBeVisible()

  // 共享入口 → 默认 Skill，共享页顶部选项卡 2 个
  await page.getByTestId('nav-shared').click()
  await expect(page).toHaveURL(/\/app\/skill$/)
  const tabbar = page.getByTestId('tabbar')
  await expect(tabbar.getByRole('link')).toHaveCount(2)
  for (const t of ['Skill', 'MCP']) {
    await expect(tabbar.getByText(t, { exact: true })).toBeVisible()
  }

  // O17 反向断言：旧导航项不得出现
  const rail = (await page.getByTestId('left-rail').textContent()) ?? ''
  expect(rail).not.toContain('共享中心')
  expect(rail).not.toContain('自动化')
})

test('A2 · 文章列表接真数据：3 篇 R1 造数文章标题', async ({ page }) => {
  await page.goto('/app/article')
  for (const title of R1_ARTICLES) {
    await expect(page.getByRole('button', { name: title })).toBeVisible()
  }
})

test('A3 · 详情渲染 markdown：.prose 结构 + 无字面量标记', async ({ page }) => {
  await page.goto('/app/article')
  await page.getByRole('button', { name: 'R1 文章-A' }).click()

  await expect(page.getByTestId('article-title')).toHaveText('R1 文章-A')

  const prose = page.getByTestId('article-prose')
  await expect(prose.locator('h1').first()).toBeVisible()
  await expect(prose.locator('p').first()).toBeVisible()
  await expect(prose.locator('code').first()).toBeVisible()

  await expect(prose).toContainText('这是 R1 造数正文的特征串')

  const text = (await prose.textContent()) ?? ''
  expect(text).not.toContain('**')
  expect(text).not.toContain('## ')
})

test('A4 · 深链：/app/article?path= 直达并恢复同一篇', async ({ page }) => {
  await page.goto('/app/article')
  await page.getByRole('button', { name: 'R1 文章-A' }).click()
  await expect(page.getByTestId('article-title')).toHaveText('R1 文章-A')

  const treeResp = await page.request.get('/api/article/tree')
  const tree = (await treeResp.json()).data as Array<{
    name: string
    path: string
    type: string
  }>
  const file = tree.find((n) => n.name === 'R1 文章-A.md')
  expect(file).toBeTruthy()

  const resp = await page.goto(
    `/app/article?path=${encodeURIComponent(file!.path)}`
  )
  expect(resp?.status()).toBe(200)
  await expect(page.getByTestId('article-title')).toHaveText('R1 文章-A')
})

test('A10 · 视觉对齐：菜单行高 34px，激活态背景 = --primary', async ({ page }) => {
  await page.goto('/app/article')
  const active = page.getByTestId('nav-article')

  const height = await active.evaluate((el) => getComputedStyle(el).height)
  expect(height).toBe('34px')

  const bg = await active.evaluate((el) => getComputedStyle(el).backgroundColor)
  const primary = await page.evaluate(() =>
    getComputedStyle(document.documentElement)
      .getPropertyValue('--primary')
      .trim()
  )
  const resolved = await page.evaluate((value) => {
    const probe = document.createElement('div')
    probe.style.backgroundColor = value
    document.body.appendChild(probe)
    const c = getComputedStyle(probe).backgroundColor
    probe.remove()
    return c
  }, primary)
  expect(bg).toBe(resolved)
})

test('A6 · 空态：清空文章后显示「暂无文章」且无 console 报错', async ({ page }) => {
  const consoleErrors: string[] = []
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text())
  })
  page.on('pageerror', (err) => consoleErrors.push(err.message))

  // R1.2：只删工厂造出的 3 篇（按标题白名单），不遍历全树、不删其它文件。
  const R1_FILES = new Set(R1_ARTICLES.map((t) => t + '.md'))
  type Node = { name: string; path: string; type: string; children?: Node[] }
  const treeResp = await page.request.get('/api/article/tree')
  const tree = (await treeResp.json()).data as Node[]

  const toDelete: string[] = []
  const walk = (nodes: Node[]) => {
    for (const node of nodes ?? []) {
      if (node.type === 'file' && R1_FILES.has(node.name)) toDelete.push(node.path)
      if (node.children) walk(node.children)
    }
  }
  walk(tree)

  expect(toDelete).toHaveLength(3)
  for (const p of toDelete) {
    await page.request.delete(`/api/article/document?path=${encodeURIComponent(p)}`)
  }

  await page.goto('/app/article')
  await expect(page.getByTestId('article-empty')).toHaveText('暂无文章')
  expect(consoleErrors).toEqual([])
})
