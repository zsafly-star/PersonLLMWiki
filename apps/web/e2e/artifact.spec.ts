import { expect, test } from '@playwright/test'

// v1.10.0 P4/P6 的界面与接口面。
// 公众号抓取本身不在这里跑（e2e 不出外网）：解析与图片本地化由 pytest
// tests/knowledge/test_wechat_ingest.py 用离线 fixture 覆盖。

test('A32 · 导入公众号弹窗：URL 校验与取消', async ({ page }) => {
  await page.goto('/app/artifact')
  await page.waitForLoadState('networkidle')

  await page.getByTestId('artifact-import-wechat').click()
  await expect(page.getByTestId('artifact-import-wechat-dialog')).toBeVisible()

  const confirm = page.getByTestId('artifact-import-wechat-confirm')
  await expect(confirm).toBeDisabled()                       // 空 URL 不许提交

  await page.getByTestId('artifact-import-wechat-url').fill('ftp://example.com/x')
  await expect(confirm).toBeDisabled()                       // 非 http(s) 不许提交

  await page.getByTestId('artifact-import-wechat-url').fill('https://mp.weixin.qq.com/s/demo')
  await expect(confirm).toBeEnabled()

  await page.getByTestId('artifact-import-wechat-cancel').click()
  await expect(page.getByTestId('artifact-import-wechat-dialog')).toHaveCount(0)
})

test('A33 · 产物接口在隔离库里可用（list / reindex）', async ({ request }) => {
  const list = await (await request.get('/api/artifact/list')).json()
  expect(list.code).toBe(200)
  expect(Array.isArray(list.data.items)).toBe(true)
  expect(typeof list.data.total).toBe('number')

  const reindex = await (await request.post('/api/artifact/reindex', { data: { prune: true } })).json()
  expect(reindex.code).toBe(200)
  expect(reindex.data).toHaveProperty('created')
  expect(reindex.data).toHaveProperty('pruned')
  expect(reindex.data).toHaveProperty('total')
})
