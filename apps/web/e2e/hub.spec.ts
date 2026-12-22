import { expect, test } from '@playwright/test'

// v1.9.0 P2b · 能力中心（Skill / MCP）Hub 卡片页
// 判据走"计数 = 列表长度"：先问 API 要全量，再要求页面上卡片数与之相等。

type SkillResp = {
  data: { items: { name: string; installed: boolean }[]; installed: number; available: number }
}
type McpResp = {
  data: { items: { name: string; installed: boolean }[]; installed: number; available: number }
}

test('A26 · Skill Hub：卡片数 = 接口条数，过滤与搜索可用', async ({ page }) => {
  const resp = (await (await page.request.get('/api/hub/skills')).json()) as SkillResp
  const items = resp.data.items
  expect(items.length).toBeGreaterThan(0)

  await page.goto('/app/skill')
  await expect(page.getByTestId('skill-page')).toBeVisible()
  await expect(page.getByTestId('skill-grid')).toBeVisible()
  await expect(page.locator('[data-testid^="skill-card-"]')).toHaveCount(items.length)

  await expect(page.getByTestId('skill-count-installed')).toContainText(
    `已安装 ${resp.data.installed}`
  )
  await expect(page.getByTestId('skill-count-available')).toContainText(
    `未安装 ${resp.data.available}`
  )

  // 过滤：只看未安装
  const uninstalled = items.filter((s) => !s.installed).length
  await page.getByTestId('skill-filter-available').click()
  await expect(page.locator('[data-testid^="skill-card-"]')).toHaveCount(uninstalled)

  // 搜索：不存在的关键字 → 网格消失
  await page.getByTestId('skill-search').fill('zzz-不存在')
  await expect(page.getByTestId('skill-grid')).toHaveCount(0)
})

test('A27 · MCP Hub：卡片数 = 接口条数，已启用/未配置分栏', async ({ page }) => {
  const resp = (await (await page.request.get('/api/hub/mcp-servers')).json()) as McpResp
  const items = resp.data.items
  expect(items.length).toBeGreaterThan(0)

  await page.goto('/app/mcp')
  await expect(page.getByTestId('mcp-page')).toBeVisible()
  await expect(page.getByTestId('mcp-grid')).toBeVisible()
  await expect(page.locator('[data-testid^="mcp-card-"]')).toHaveCount(items.length)

  await expect(page.getByTestId('mcp-count-installed')).toContainText(
    `已启用 ${resp.data.installed}`
  )

  const uninstalled = items.filter((s) => !s.installed).length
  await page.getByTestId('mcp-filter-available').click()
  await expect(page.locator('[data-testid^="mcp-card-"]')).toHaveCount(uninstalled)
})
