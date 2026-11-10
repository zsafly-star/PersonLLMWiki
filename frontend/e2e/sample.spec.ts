import { expect, test } from '@playwright/test'

const NAV_LABELS = ['知识库', '记忆', '文章', '图片', '待办', '自动化', '共享中心', '设置']

test('样例 1 · 壳渲染：/app 显示骨架与左栏', async ({ page }) => {
  await page.goto('/app')
  await expect(page.getByTestId('shell')).toBeVisible()
  await expect(page.getByTestId('left-rail')).toBeVisible()
  for (const label of NAV_LABELS) {
    await expect(page.getByRole('link', { name: label })).toBeVisible()
  }
  // 默认落在知识库
  await expect(page).toHaveURL(/\/app\/wiki$/)
  await expect(page.getByTestId('page-title')).toHaveText('知识库')
})

test('样例 2 · 点左栏：切到文章占位页，URL 与内容同步', async ({ page }) => {
  await page.goto('/app')
  await page.getByTestId('nav-article').click()
  await expect(page).toHaveURL(/\/app\/article$/)
  await expect(page.getByTestId('page-title')).toHaveText('文章')
  // 左栏仍在（没跳出壳）
  await expect(page.getByTestId('left-rail')).toBeVisible()
})

test('样例 3 · 打开文章：history fallback 直达 /app/article 仍 200', async ({ page }) => {
  const resp = await page.goto('/app/article')
  expect(resp?.status()).toBe(200)
  await expect(page.getByTestId('shell')).toBeVisible()
  await expect(page.getByTestId('page-title')).toHaveText('文章')
})
