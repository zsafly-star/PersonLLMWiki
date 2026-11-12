import { expect, test } from '@playwright/test'

// v1.7.0 R5a · 设置页 e2e（A1–A5）+ O30（会话事件时间戳）。
// 跑在 global-setup 的临时 HOME（临时 sseditor.db），不碰真实 LLM/向量配置（A11）。

test('A1 · 版本与路径只读区：版本号 + 两条路径均渲染', async ({ page }) => {
  await page.goto('/app/settings')
  await expect(page.getByTestId('settings-version')).toHaveText(/\d/)
  await expect(page.getByTestId('settings-path-resource')).not.toHaveText('—')
  await expect(page.getByTestId('settings-path-data')).not.toHaveText('—')
})

test('A2 · LLM 新建 → 编辑 → 删除 各成功一次', async ({ page }) => {
  await page.goto('/app/settings')

  // 新建（供应商默认取 providers[0]，无需手选）
  const add = page.getByTestId('settings-llm-add')
  await expect(add).toBeEnabled()
  await add.click()
  await page.getByTestId('settings-llm-form-name').fill('R5a 测试配置')
  await page.getByTestId('settings-llm-form-model').fill('gpt-4o-mini')
  await page.getByTestId('settings-llm-form-submit').click()

  const item = page
    .locator('[data-testid^="settings-llm-item-"]')
    .filter({ hasText: 'R5a 测试配置' })
  await expect(item).toHaveCount(1)

  // 编辑
  await item.locator('button').filter({ hasText: '编辑' }).click()
  await page.getByTestId('settings-llm-form-name').fill('R5a 已改名')
  await page.getByTestId('settings-llm-form-submit').click()

  const renamed = page
    .locator('[data-testid^="settings-llm-item-"]')
    .filter({ hasText: 'R5a 已改名' })
  await expect(renamed).toHaveCount(1)
  await expect(
    page.locator('[data-testid^="settings-llm-item-"]').filter({ hasText: 'R5a 测试配置' }),
  ).toHaveCount(0)

  // 删除
  await renamed.locator('button').filter({ hasText: '删除' }).click()
  await expect(
    page.locator('[data-testid^="settings-llm-item-"]').filter({ hasText: 'R5a 已改名' }),
  ).toHaveCount(0)
})

test('A3 · LLM 测试连接：POST /test 发出且结果显示', async ({ page }) => {
  await page.goto('/app/settings')

  const add = page.getByTestId('settings-llm-add')
  await expect(add).toBeEnabled()
  await add.click()
  await page.getByTestId('settings-llm-form-name').fill('R5a 测试连接配置')
  await page.getByTestId('settings-llm-form-submit').click()

  const item = page
    .locator('[data-testid^="settings-llm-item-"]')
    .filter({ hasText: 'R5a 测试连接配置' })
  await expect(item).toHaveCount(1)

  let testCalls = 0
  page.on('request', (req) => {
    if (req.method() === 'POST' && /\/configs\/\d+\/test$/.test(req.url())) testCalls += 1
  })

  await item.locator('button').filter({ hasText: '测试' }).click()
  const result = item.locator('[data-testid^="settings-llm-test-result-"]')
  await expect(result).toHaveCount(1)
  await expect(result).not.toHaveText('测试中…')
  expect(testCalls).toBe(1)

  // 清理
  await item.locator('button').filter({ hasText: '删除' }).click()
})

test('A4 · 向量：改字段 → 保存 → API 复核值已变', async ({ page, request }) => {
  await page.goto('/app/settings')

  await page.getByTestId('settings-embedding-model').fill('text-embedding-3-small')
  await page.getByTestId('settings-embedding-base-url').fill('https://api.openai.com/v1')
  await page.getByTestId('settings-embedding-save').click()

  await expect(page.getByTestId('settings-embedding-msg')).toHaveText('已保存')
  await expect(page.getByTestId('settings-embedding-model-current')).toHaveText(
    'text-embedding-3-small',
  )

  // API 复核（脱离 UI，直接读契约端点）
  const resp = await request.get('/api/embedding/config')
  const json = await resp.json()
  expect(json.data.model).toBe('text-embedding-3-small')
  expect(json.data.base_url).toBe('https://api.openai.com/v1')
})

test('A5 · DSH 只读：状态渲染、无启停/插件/升级入口', async ({ page }) => {
  await page.goto('/app/settings')

  await expect(page.getByTestId('settings-dsh-status')).not.toHaveText('加载中…')

  // 四类危险动作入口不得出现在渲染结果中（§18.3/A6 与后端路由呼应）
  const html = await page.content()
  expect(html).not.toContain('dsh/start')
  expect(html).not.toContain('dsh/stop')
  expect(html).not.toContain('install-plugin')
  expect(html).not.toContain('launch-installer')
  expect(html).not.toContain('upgrade/apply')
})

test('O30 · 会话事件流含时间戳（打印稿可见）', async ({ page }) => {
  await page.goto('/app/chat/csR4A_R2')
  const ts = page.locator('[data-testid^="event-time-"]')
  await expect(ts).toHaveCount(4)
  await expect(ts.first()).toHaveText(/\d{2}:\d{2}:\d{2}/)
})
