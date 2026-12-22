import { expect, test } from '@playwright/test'

// v1.10.1 A2/A3/A4：证明"抽组件"没有把视觉与交互抽坏。
// 这些断言是**结构/度量**级的，不靠截图比对。

test('A2 · 树行高 34px、每级缩进 12px（composed/tokens 生效）', async ({ page, request }) => {
  const tree = await (await request.get('/api/article/tree')).json()
  const stack = [...(tree.data ?? [])]
  let root = ''
  while (stack.length) {
    const n = stack.shift()
    if (n.type === 'file') {
      root = n.path.slice(0, Math.max(n.path.lastIndexOf('\\'), n.path.lastIndexOf('/')))
      break
    }
    stack.push(...(n.children ?? []))
  }
  expect(root).not.toBe('')

  const l1 = await (await request.post('/api/article/folder', {
    data: { parent_path: root, name: 'LAYER-L1' },
  })).json()
  await request.post('/api/article/folder', {
    data: { parent_path: l1.data.path, name: 'LAYER-L2' },
  })

  try {
    await page.goto('/app/article')
    await page.waitForLoadState('networkidle')

    const measure = async (testId: string) =>
      page.getByTestId(testId).evaluate((el) => {
        const row = el.parentElement as HTMLElement
        const cs = getComputedStyle(row)
        return { height: row.getBoundingClientRect().height, paddingLeft: parseFloat(cs.paddingLeft) }
      })

    const first = await measure('article-folder-LAYER-L1')
    const second = await measure('article-folder-LAYER-L2')

    expect(first.height).toBeCloseTo(34, 0)
    expect(second.height).toBeCloseTo(34, 0)
    expect(second.paddingLeft - first.paddingLeft).toBeCloseTo(12, 0)
  } finally {
    await request.delete(`/api/article/document?path=${encodeURIComponent(l1.data.path)}`)
  }
})

test('A3 · 图片页树只列文件夹（FileTree showFiles=false）', async ({ page }) => {
  await page.goto('/app/picture')
  await page.waitForLoadState('networkidle')

  const tree = page.getByTestId('picture-tree')
  await expect(tree).toBeVisible()

  // 目录图标必须有；文件图标（FileText）必须一个都没有
  expect(await tree.locator('svg.lucide-folder, svg.lucide-folder-open').count()).toBeGreaterThan(0)
  expect(await tree.locator('svg.lucide-file-text').count()).toBe(0)
})

test('A4 · 文章搜索走扁平 ListRow，点开仍能选中', async ({ page }) => {
  await page.goto('/app/article')
  await page.waitForLoadState('networkidle')

  await page.getByTestId('article-search').fill('R1 文章-A')
  const flat = page.getByTestId('article-file-R1 文章-A.md')
  await expect(flat).toBeVisible()
  await flat.click()

  await expect(page.getByTestId('article-title')).toContainText('R1 文章-A')
})
