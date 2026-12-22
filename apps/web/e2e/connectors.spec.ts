import { expect, test } from '@playwright/test'

// v1.14.0 A1–A4：接入页 —— 插件卡片、配置保存、测试失败可读、状态随配置变化
test('A1–A4 · 接入页：内置卡片 + 企业微信配置 + 测试反馈', async ({ page }) => {
  await page.goto('/app/connectors')
  await expect(page.getByTestId('connectors-grid')).toBeVisible()

  for (const id of ['wechat', 'web', 'doc', 'wecom']) {
    await expect(page.getByTestId(`connector-card-${id}`)).toBeVisible()
  }
  // 内置三个已就绪；企业微信没有 cli_path → 待配置
  await expect(page.getByTestId('connector-status-doc')).toHaveText('已就绪')
  await expect(page.getByTestId('connector-status-wecom')).toHaveText('待配置')

  // 内置接入器没有必要配置：不出现「配置」按钮，改成"无需配置 + 去导入"
  await expect(page.getByTestId('connector-config-doc')).toHaveCount(0)
  await expect(page.getByTestId('connector-hint-doc')).toContainText('无需配置')
  await expect(page.getByTestId('connector-goto-doc')).toBeVisible()

  // 配一个不存在的 CLI 路径：保存成功，状态变已就绪（配置齐了，但命令还没装）
  await page.getByTestId('connector-config-wecom').click()
  await expect(page.getByTestId('connector-config-dialog')).toBeVisible()
  await page.getByTestId('plugin-field-cli_path').fill('wecom-cli-not-installed')
  await page.getByTestId('connector-config-save').click()
  await expect(page.getByTestId('connector-status-wecom')).toHaveText('已就绪')

  // 测试：命令不存在 → 可读错误，不是崩溃
  await page.getByTestId('connector-test-wecom').click()
  await expect(page.getByTestId('connector-notice-wecom')).toContainText(/找不到命令|未授权/)

  // 「去导入」跳到产物页
  await page.getByTestId('connector-goto-doc').click()
  await expect(page).toHaveURL(/\/app\/artifact/)
  await page.goBack()

  // 配置确实落盘：刷新后仍是已就绪
  await page.reload()
  await expect(page.getByTestId('connector-status-wecom')).toHaveText('已就绪')
})
