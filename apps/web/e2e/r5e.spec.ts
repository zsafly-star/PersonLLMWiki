import { expect, test } from '@playwright/test'

// v1.7.0 R5e 302 切流（§22.4，判据 A1/A2/A3/A4/A12）。
// 已迁移的旧 /traveler* 页面 302 到 /app/*；pool（legacy island #2）、
// 打印页、API 透传；壳内 /traveler* 导航整页跳 SPA（Q5）。

test('A1 · 旧地址 302 到 SPA（ticket 透传 + 快捷路径）', async ({ page }) => {
  const cases: [string, string][] = [
    ['/traveler?tab=run', '/app/run'],
    ['/traveler?tab=run&ticket=T009', '/app/run?ticket=T009'],
    ['/traveler?tab=roles', '/app/roles'],
    ['/traveler?tab=chats', '/app/chats'],
    ['/traveler?tab=routes', '/app/routes'],
    ['/traveler/routes', '/app/routes'],
    ['/traveler/roles', '/app/roles'],
  ]
  for (const [from, to] of cases) {
    const resp = await page.request.get(from, { maxRedirects: 0 })
    expect(resp.status(), `${from} 应 302`).toBe(302)
    expect(resp.headers()['location'], `${from} 应跳 ${to}`).toBe(to)
  }
})

test('A1b · /traveler 无 tab 默认落地 /app/run（Q1）', async ({ page }) => {
  const resp = await page.request.get('/traveler', { maxRedirects: 0 })
  expect(resp.status()).toBe(302)
  expect(resp.headers()['location']).toBe('/app/run')
})

test('A2 · 需求池保留：/traveler?tab=pool 仍 200 渲染', async ({ page }) => {
  await page.goto('/traveler?tab=pool')
  await expect(page.locator('.pool-page')).toBeVisible()
  await expect(page.locator('.pool-h1')).toHaveText('需求池')
})

test('A3 · 打印页保留：/traveler/ticket/<id>/print 仍 200', async ({ page }) => {
  const resp = await (await page.request.get('/api/traveler/tickets?limit=1')).json()
  const tid = resp?.data?.items?.[0]?.id as string | undefined
  expect(tid, '需至少有 1 张工单').toBeTruthy()

  await page.goto(`/traveler/ticket/${tid}/print`)
  await expect(page.locator('.sheet')).toBeVisible()
  await expect(page).toHaveTitle(new RegExp(tid!))
})

test('A4 · /app/run 经 PLW 直连 200（无死循环）', async ({ page }) => {
  await page.goto('/app/run')
  await expect(page).toHaveURL(/\/app\/run$/)
  await expect(page.getByTestId('run-title')).toBeVisible()
})

test('A12 · 壳内点「角色」→ 整页跳 /app/roles（Q5）', async ({ page }) => {
  // /shell 头部有同步外链（fonts.googleapis ×2 + cdn.jsdelivr.net lucide）。
  // lucide 是同步 <script>，会阻塞 HTML 解析；两段字体 CSS 又会阻塞其后的本地同步
  // <script>——三者都拖住 DOMContentLoaded，网络偶发慢即 30s 超时（R5d.2 flake）。
  // 本测试不依赖这些外链，拦截丢弃保证确定性；产品侧本地化记 O47 另行排期。
  await page.route(/fonts\.(googleapis|gstatic)\.com|cdn\.jsdelivr\.net/, r => r.abort())
  await page.goto('/shell', { waitUntil: 'domcontentloaded' })
  await page.locator('[data-page="/traveler?tab=roles"]').click()
  await expect(page).toHaveURL(/\/app\/roles$/)
  await expect(page.getByTestId('roles-list')).toBeVisible()
})
