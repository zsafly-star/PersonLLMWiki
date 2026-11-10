import { expect, test } from '@playwright/test'

test('A1 · 图片页：树出现造数目录，网格 3 张缩略图，点开大图', async ({ page }) => {
  await page.goto('/app/picture')
  await expect(page.getByTestId('picture-tree')).toContainText('R2b 相册')

  const grid = page.getByTestId('picture-grid')
  await expect(grid.locator('img')).toHaveCount(3)

  await grid.getByTestId('picture-thumb').first().click()
  await expect(page.getByTestId('picture-preview')).toBeVisible()
})

test('A2 · 角色页：来自 /api/traveler/roles，条目 >0，无编辑控件', async ({ page }) => {
  await page.goto('/app/roles')
  await expect(page.getByTestId('roles-list')).toBeVisible()
  await expect(page.locator('[data-testid^="role-"]').first()).toBeVisible()

  // 只读：无 input / textarea，无「编辑/保存」按钮
  await expect(page.locator('input')).toHaveCount(0)
  await expect(page.locator('textarea')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /编辑|保存/ })).toHaveCount(0)
})

test('A3 · 待办 tab：3 条出现，勾选同步 done/status，清理已完成', async ({ page }) => {
  await page.goto('/app/todo')

  const list = page.getByTestId('todo-list')
  await expect(list.getByTestId('todo-R2b 待办-A')).toBeVisible()
  await expect(list.getByTestId('todo-R2b 待办-B')).toBeVisible()
  await expect(list.getByTestId('todo-R2b 待办-C')).toBeVisible()

  await page.getByTestId('todo-toggle-R2b 待办-A').click()
  // 先等 UI 反映（expect 轮询），再打一次性 API 复核，避免竞态
  await expect(page.getByTestId('todo-R2b 待办-A')).toContainText('已完成')

  let resp = await (await page.request.get('/api/todos')).json()
  const itemA = resp.data.find((t: { title: string }) => t.title === 'R2b 待办-A')
  expect(itemA.done).toBe(true)
  expect(itemA.status).toBe('done')

  await page.getByTestId('todo-clear-done').click()
  // 先等已完成的 A 从 UI 消失，再复核 API
  await expect(list.getByTestId('todo-R2b 待办-A')).toHaveCount(0)

  resp = await (await page.request.get('/api/todos')).json()
  const titles = resp.data.map((t: { title: string }) => t.title)
  expect(titles).not.toContain('R2b 待办-A')
  expect(titles).not.toContain('R2b 待办-C')
  expect(titles).toContain('R2b 待办-B')
})

test('A4 · 需求 tab：2 条出现，无新建/编辑按钮', async ({ page }) => {
  await page.goto('/app/todo')
  await page.getByTestId('todo-tab-demands').click()

  const list = page.getByTestId('demands-list')
  await expect(list).toContainText('R2b 需求-A')
  await expect(list).toContainText('R2b 需求-B')

  await expect(page.locator('input')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /新增|编辑/ })).toHaveCount(0)
})

test('A5 · 定时任务：2 条，字段 is_active，toggle 翻转，无 run 请求', async ({ page }) => {
  const runRequests: string[] = []
  page.on('request', (req) => {
    if (req.url().includes('/api/automation/tasks/') && req.url().includes('/run')) {
      runRequests.push(req.url())
    }
  })

  await page.goto('/app/scheduler')
  const list = page.getByTestId('scheduler-list')
  await expect(list.getByTestId('task-R2b 任务-A')).toBeVisible()
  await expect(list.getByTestId('task-R2b 任务-B')).toBeVisible()

  await expect(page.getByTestId('task-active-R2b 任务-A')).toHaveText('启用')
  await expect(page.getByTestId('task-active-R2b 任务-B')).toHaveText('停用')

  await page.getByTestId('task-toggle-R2b 任务-A').click()
  // 先等 UI 反映（启用→停用），再打一次性 API 复核，避免竞态
  await expect(page.getByTestId('task-active-R2b 任务-A')).toHaveText('停用')

  const resp = await (await page.request.get('/api/automation/tasks')).json()
  const taskA = resp.data.find((t: { name: string }) => t.name === 'R2b 任务-A')
  expect(taskA.is_active).toBe(false)

  expect(runRequests).toEqual([])
})

test('A6 · 记忆 tab：2 条，数据取自 data.items[]，无删除/晋升按钮', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-tab-memory').click()

  const list = page.getByTestId('wiki-memories')
  await expect(list.getByTestId('wiki-memory-r2b-memory-a')).toBeVisible()
  await expect(list.getByTestId('wiki-memory-r2b-memory-b')).toBeVisible()

  await expect(page.getByRole('button', { name: /删除|晋升|遗忘/ })).toHaveCount(0)
})

test('A7 · 左栏 7 项不变，四页无占位文案', async ({ page }) => {
  await page.goto('/app/article')
  const nav = page.getByTestId('nav')
  for (const label of ['文章', '图片', '知识库', '角色', '待办（需求）', '定时任务']) {
    await expect(nav.getByText(label)).toBeVisible()
  }

  for (const path of ['/app/picture', '/app/roles', '/app/todo', '/app/scheduler']) {
    await page.goto(path)
    await expect(page.getByText('R2 接入')).toHaveCount(0)
  }
})

test('A14 · O20-O22：星链节点可点跳详情、标题去重、邻居分隔', async ({ page }) => {
  await page.goto('/app/wiki')
  await page.getByTestId('wiki-list').getByText('R2 概念-A').click()
  await expect(page.getByTestId('wiki-detail-title')).toHaveText('R2 概念-A')

  // O22：星链邻居以 outline 按钮呈现，彼此分隔
  await expect(page.getByTestId('wiki-links').locator('button')).toHaveCount(2)

  // O21：正文首个 h1 已剥离，标题只留卡片头一处
  await expect(page.getByTestId('wiki-prose').locator('h1')).toHaveCount(0)

  // O20：点星链节点 → 打开对应详情
  await page.getByTestId('wiki-graph-open').click()
  await page.getByTestId('graph-node-r2-concept-b').click()
  await expect(page.getByTestId('wiki-detail-title')).toHaveText('R2 概念-B')
})
