import { expect, test } from '@playwright/test'

test('A1 · 图片页：树出现造数目录，网格 3 张缩略图，点开大图', async ({ page }) => {
  await page.goto('/app/picture')
  await expect(page.getByTestId('picture-tree')).toContainText('R2b 相册')

  const grid = page.getByTestId('picture-grid')
  await expect(grid.locator('img')).toHaveCount(3)

  await grid.getByTestId('picture-thumb').first().click()
  await expect(page.getByTestId('picture-preview')).toBeVisible()
})

test('A6 · 知识库「来源」tab 只列文章，记忆走 Memory 页入口', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-tab-sources').click()
  await expect(page.getByTestId('wiki-source-list')).toBeVisible()

  // 来源里不再有记忆条目（记忆属于记忆域）
  await expect(page.locator('[data-testid^="wiki-source-item-m:"]')).toHaveCount(0)

  // 文章条目：点开右侧渲染 markdown
  const firstArticle = page.locator('[data-testid^="wiki-source-item-a:"]').first()
  await expect(firstArticle).toBeVisible()
  await firstArticle.click()
  await expect(page.getByTestId('wiki-source-detail-badge')).toHaveText('文章')
  await expect(page.getByTestId('wiki-source-detail').locator('article')).toBeVisible()
  const articleText = await page.getByTestId('wiki-source-detail').locator('article').innerText()
  expect(articleText.length).toBeGreaterThan(0)

  // 记忆入口 → 跳 Memory 页
  await expect(page.getByTestId('wiki-source-goto-memory')).toBeVisible()
  await page.getByTestId('wiki-source-goto-memory').click()
  await expect(page).toHaveURL(/\/app\/memory$/)
})

test('A7 · 左栏知识五项 + 共享入口，共享页选项卡可切，各页无占位文案', async ({ page }) => {
  await page.goto('/app/article')
  const nav = page.getByTestId('nav')
  for (const label of ['文章', '图片', '知识库', '素材', 'Memory', '共享']) {
    await expect(nav.getByText(label, { exact: true })).toBeVisible()
  }

  // 知识页无选项卡条（子页直挂左栏）
  await expect(page.getByTestId('tabbar')).toHaveCount(0)

  // 共享页：顶部选项卡 2 个
  await page.goto('/app/mcp')
  const tabbar = page.getByTestId('tabbar')
  for (const t of ['Skill', 'MCP']) {
    await expect(tabbar.getByText(t, { exact: true })).toBeVisible()
  }

  for (const path of ['/app/picture']) {
    await page.goto(path)
    await expect(page.getByText('R2 接入')).toHaveCount(0)
  }
})

test('A8 · Memory 页：默认看待确认 + 左列表/右详情 + 新增/撤回', async ({ page }) => {
  const resp = (await (await page.request.get('/api/memory/list?limit=500')).json()) as {
    data: { total: number; items: { slug: string; status: string }[] }
  }
  const autoCount = resp.data.items.filter((m) => m.status === 'auto').length
  const revokedCount = resp.data.items.filter((m) => m.status === 'revoked').length

  await page.goto('/app/memory')
  await expect(page.getByTestId('memory-page')).toBeVisible()
  // 默认筛选 = 待确认（不是全量）
  await expect(page.getByTestId('memory-count')).toHaveText(`${autoCount} 条`)

  // 状态下拉：切到「已撤回」，条数跟着变
  await page.getByTestId('memory-status-select').click()
  await page.getByTestId('memory-status-opt-revoked').click()
  await expect(page.getByTestId('memory-count')).toHaveText(`${revokedCount} 条`)
  await page.getByTestId('memory-status-select').click()
  await page.getByTestId('memory-status-opt-auto').click()
  await expect(page.getByTestId('memory-count')).toHaveText(`${autoCount} 条`)

  // 左列表选中 → 右详情显示完整正文
  await page.getByTestId('memory-row-r2b-memory-a').click()
  await expect(page.getByTestId('memory-detail')).toContainText('R2b 记忆-A')

  // 新增一条 → 自动选中并出现在左列表
  await page.getByTestId('memory-new').click()
  await page.getByTestId('memory-new-input').fill('E2E 新增记忆正文：用于验收 Memory 页写入。')
  await page.getByTestId('memory-new-save').click()
  const newRow = page.locator('[data-testid^="memory-row-manual_"]').first()
  await expect(newRow).toBeVisible()

  // 撤回（软删除）→ 筛选自动切到「已撤回」，状态变 revoked，按钮禁用
  await page.getByTestId('memory-action-forget').click()
  await page.getByTestId('memory-forget-confirm').click()
  await expect(page.getByTestId('memory-detail')).toContainText('revoked')
  await expect(page.getByTestId('memory-action-forget')).toBeDisabled()

  // 数据落盘：revoked 的那条在接口里能查到
  const after = (await (await page.request.get('/api/memory/list?limit=500')).json()) as {
    data: { items: { slug: string; status: string }[] }
  }
  expect(after.data.items.some((m) => m.status === 'revoked')).toBe(true)
})

test('A14 · O20-O22：星链节点可点跳详情、标题去重、邻居分隔', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-list').getByText('R2 概念-A').click()
  await expect(page.getByTestId('wiki-detail-title')).toHaveText('R2 概念-A')

  // O22：星链邻居以 outline 按钮呈现，彼此分隔
  await expect(page.getByTestId('wiki-links').locator('button')).toHaveCount(2)

  // O21：正文首个 h1 已剥离，标题只留卡片头一处
  await expect(page.getByTestId('wiki-prose').locator('h1')).toHaveCount(0)

  // O20：点星链节点 → 打开对应详情（v1.9.0 P3a：入口从「星链图」按钮改为「星链」tab）
  await page.getByTestId('wiki-tab-graph').click()
  await page.getByTestId('graph-node-r2-concept-b').click()
  await expect(page.getByTestId('wiki-detail-title')).toHaveText('R2 概念-B')
})
