import { expect, test } from '@playwright/test'

// v1.9.0 P2c · 图片页增删（判据见 task/v1.9.0.md）
// 自建自删：新建文件夹 → 上传 → 删图 → 删夹，跑完回到原状（不影响 r2b 的 3 张造数图）。

// 1x1 透明 PNG
const PNG_1PX = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==',
  'base64'
)

test('A23 · 新建文件夹 → 上传 → 批量删除 → 删除文件夹', async ({ page }) => {
  await page.goto('/app/picture')
  await page.waitForLoadState('networkidle')

  // 新建文件夹（左侧目录头）
  await page.getByTestId('picture-new-folder').click()
  await page.getByTestId('picture-folder-input').fill('E2E 图片夹')
  await page.getByTestId('picture-folder-confirm').click()

  const folder = page.getByRole('button', { name: 'E2E 图片夹' })
  await expect(folder).toBeVisible()
  await folder.click()
  await expect(page.getByTestId('picture-folder-title')).toHaveText('E2E 图片夹')

  // 上传一张
  await page
    .getByTestId('picture-upload-input')
    .setInputFiles({ name: 'e2e.png', mimeType: 'image/png', buffer: PNG_1PX })
  await expect(page.getByTestId('picture-thumb')).toHaveCount(1)
  await expect(page.getByTestId('picture-grid')).toContainText('e2e.png')

  // 搜索能过滤到它
  await page.getByTestId('picture-search').fill('e2e')
  await expect(page.getByTestId('picture-thumb')).toHaveCount(1)
  await page.getByTestId('picture-search').fill('zzz-不存在')
  await expect(page.getByTestId('picture-thumb')).toHaveCount(0)
  await page.getByTestId('picture-search').fill('')

  // 勾选 → 批量删除
  await page.getByTestId('picture-check').click()
  await expect(page.getByTestId('picture-checked-count')).toHaveText('已选 1 张')
  await page.getByTestId('picture-delete-selected').click()
  await page.getByTestId('picture-delete-images-confirm').click()
  await expect(page.getByTestId('picture-thumb')).toHaveCount(0)

  // 删除文件夹
  await page.getByTestId('picture-delete-folder').click()
  await page.getByTestId('picture-delete-folder-confirm').click()
  await expect(page.getByRole('button', { name: 'E2E 图片夹' })).toHaveCount(0)
})
