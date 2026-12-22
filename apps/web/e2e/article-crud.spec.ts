import { expect, test } from '@playwright/test'

// v1.9.0 P2 · 文章页增删改查（判据见 task/v1.9.0.md §4）
// 每条用例自建自删，跑完树回到原状——不影响 sample.spec 里「删空后显示暂无文章」的断言。

test('A20 · 新建文档 → 编辑保存 → 重命名 → 删除', async ({ page }) => {
  await page.goto('/app/article')
  await page.waitForLoadState('networkidle')

  // 新建（落在文章根）
  await page.getByTestId('article-new-doc').click()
  const created = page.getByRole('button', { name: /^无标题文档/ }).first()
  await expect(created).toBeVisible()
  await created.click()
  await expect(page.getByTestId('article-title')).toContainText('无标题文档')

  // 编辑 → 保存（v1.10.0 D8：CodeMirror 6 是 contenteditable，不能用 fill()）
  await page.getByTestId('article-edit').click()
  const draft = page.getByTestId('article-draft')
  await draft.click()
  await page.keyboard.press('Control+End')
  await draft.pressSequentially('# E2E 标题\n\nE2E-CRUD-标记\n')
  await page.getByTestId('article-save').click()
  await expect(page.getByTestId('article-prose')).toContainText('E2E-CRUD-标记')

  // 预览（服务端渲染）
  await page.getByTestId('article-edit').click()
  await page.getByTestId('article-preview-toggle').click()
  await expect(page.getByTestId('article-preview')).toContainText('E2E-CRUD-标记')
  await page.getByTestId('article-cancel-edit').click()

  // 重命名
  await page.getByTestId('article-rename').click()
  await page.getByTestId('article-name-input').fill('E2E 改名后')
  await page.getByTestId('article-name-confirm').click()
  await expect(page.getByTestId('article-title')).toContainText('E2E 改名后')

  // 删除
  await page.getByTestId('article-delete').click()
  await page.getByTestId('article-delete-confirm').click()
  await expect(page.getByRole('button', { name: 'E2E 改名后' })).toHaveCount(0)
})

test('A21 · 新建文件夹 → 进夹新建文档 → 删除文件夹（含内容）', async ({ page }) => {
  await page.goto('/app/article')
  await page.waitForLoadState('networkidle')

  await page.getByTestId('article-new-folder').click()
  await page.getByTestId('article-name-input').fill('E2E 临时夹')
  await page.getByTestId('article-name-confirm').click()

  const folder = page.getByRole('button', { name: 'E2E 临时夹' })
  await expect(folder).toBeVisible()
  await folder.click()
  await expect(page.getByTestId('article-folder-title')).toHaveText('E2E 临时夹')

  await page.getByTestId('article-new-doc-in-folder').click()
  await expect(page.getByTestId('article-title')).toContainText('无标题文档')

  // 回到文件夹并删除（连同夹里的文档）
  await page.getByRole('button', { name: 'E2E 临时夹' }).click()
  await page.getByTestId('article-delete').click()
  await page.getByTestId('article-delete-confirm').click()

  await expect(page.getByRole('button', { name: 'E2E 临时夹' })).toHaveCount(0)
})

test('A22 · 搜索过滤：输入关键字只剩匹配文章', async ({ page }) => {
  await page.goto('/app/article')
  await page.waitForLoadState('networkidle')

  await expect(page.getByRole('button', { name: 'R1 文章-A' })).toBeVisible()
  await page.getByTestId('article-search').fill('文章-B')
  await expect(page.getByRole('button', { name: 'R1 文章-B' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'R1 文章-A' })).toHaveCount(0)

  await page.getByTestId('article-search').fill('')
  await expect(page.getByRole('button', { name: 'R1 文章-A' })).toBeVisible()
})
