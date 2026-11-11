import { expect, test, type Page } from '@playwright/test'
import fs from 'node:fs/promises'

// v1.7.0 R4a · 会话详情页（判据 A1-A17，§17.5）。造数见 factory.py §17.7。

const R4A_MAIN = 'csR4A_R2' // 正常：step=制作 round=2，final 首句 + 2 evidence
const R4A_PREV = 'csR4A_R1' // 上一轮：同 step=制作 round=1
const R4A_FALLBACK = 'csR4A_FB' // 回退：无 final，verdict_raw 纯 JSON
const R4A_RUNNING = 'csR4A_RUN' // 运行中：供 composer

async function gotoChat(page: Page, id: string) {
  await page.goto(`/app/chat/${encodeURIComponent(id)}`)
  await expect(page.getByTestId('chat-title')).toBeVisible()
}

test('A1 · 深链直达：标题含会话 id 与工序', async ({ page }) => {
  await gotoChat(page, R4A_MAIN)
  await expect(page.getByTestId('chat-title')).toContainText(R4A_MAIN)
  await expect(page.getByTestId('chat-title')).toContainText('制作')
})

test('A2 · 结论区：徽章 + 首句 + ≤2 证据', async ({ page }) => {
  await gotoChat(page, R4A_MAIN)
  await expect(page.getByTestId('chat-verdict')).toHaveText('通过')
  // final.payload.text 首句（按 。切）
  await expect(page.getByTestId('chat-conclusion')).toContainText('制作完成，产出符合预期')
  await expect(page.getByTestId('chat-evidence-0')).toHaveText('src/app.py#L10')
  await expect(page.getByTestId('chat-evidence-1')).toHaveText('tests/test_app.py#L5')
})

test('A3 · 无 final 只有 verdict_raw → 结论回退解析', async ({ page }) => {
  await gotoChat(page, R4A_FALLBACK)
  await expect(page.getByTestId('chat-verdict')).toHaveText('未通过')
  await expect(page.getByTestId('chat-conclusion')).toContainText('自检发现缺陷，需要修复')
  await expect(page.getByTestId('chat-evidence-0')).toHaveText('a.md#L3')
})

test('A4 · 事件流渲染 ≥3 条，seq 升序无重复', async ({ page }) => {
  await gotoChat(page, R4A_MAIN)
  const evs = page.locator('[data-testid^="chat-event-"]')
  await expect(evs).toHaveCount(4)
  await expect(page.getByTestId('chat-events')).toContainText('请完成制作工序')
  await expect(page.getByTestId('chat-events')).toContainText('edit_file')
  // seq 升序无重复：提取 testid 中的 seq 校验
  const seqs = await evs.evaluateAll((els) =>
    els.map((e) => Number((e.getAttribute('data-testid') || '').split('-').pop()))
  )
  expect(seqs).toEqual([...seqs].sort((a, b) => a - b))
  expect(new Set(seqs).size).toBe(seqs.length)
})

test('A5 · 元信息：round/状态/耗时/工序/角色 五项渲染', async ({ page }) => {
  await gotoChat(page, R4A_MAIN)
  await expect(page.getByTestId('chat-round')).toHaveText('2')
  await expect(page.getByTestId('chat-status')).toHaveText('通过')
  await expect(page.getByTestId('chat-duration')).toHaveText('5m0s')
  await expect(page.getByTestId('chat-step')).toHaveText('制作')
  await expect(page.getByTestId('chat-role')).toHaveText('开发方')
})

test('A6 · 续话：POST /message body 是 {text}，事件流新增 role:user', async ({ page }) => {
  const bodies: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'POST' && req.url().includes('/message')) {
      bodies.push(req.postData() ?? '')
    }
  })

  await gotoChat(page, R4A_RUNNING)
  await expect(page.getByTestId('chat-events')).toContainText('开始收口')

  await page.getByTestId('chat-composer-input').fill('追加一条指令')
  await page.getByTestId('chat-composer-send').click()

  await expect(page.getByTestId('chat-events')).toContainText('追加一条指令', {
    timeout: 5000,
  })
  expect(bodies).toHaveLength(1)
  expect(JSON.parse(bodies[0])).toEqual({ text: '追加一条指令' })
})

test('A7 · 导出 MD：下载文件 + 零后端写请求', async ({ page }) => {
  const writes: string[] = []
  page.on('request', (req) => {
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(req.method())) {
      writes.push(`${req.method()} ${req.url()}`)
    }
  })

  await gotoChat(page, R4A_MAIN)
  const downloadPromise = page.waitForEvent('download')
  await page.getByTestId('chat-export').click()
  const download = await downloadPromise
  expect(download.suggestedFilename()).toBe(`${R4A_MAIN}.md`)

  const path = await download.path()
  const text = await fs.readFile(path!, 'utf-8')
  expect(text).toContain(`# 会话 ${R4A_MAIN}`)
  expect(text).toContain('**结论：通过')
  expect(writes).toEqual([])
})

test('A9 · 对比上一轮：有则双列，无则禁用', async ({ page }) => {
  await gotoChat(page, R4A_MAIN)
  await expect(page.getByTestId('chat-compare')).toBeEnabled()
  await page.getByTestId('chat-compare').click()
  await expect(page.getByTestId('chat-compare-panel')).toBeVisible()
  await expect(page.getByTestId('chat-compare-prev')).toContainText('制作未通过，需要返工')

  await gotoChat(page, R4A_FALLBACK)
  await expect(page.getByTestId('chat-compare')).toBeDisabled()
})

test('A8 · 打印：stub window.print → 被调用 1 次', async ({ page }) => {
  await gotoChat(page, R4A_MAIN)
  await page.evaluate(() => {
    ;(window as unknown as { __printCalls: number }).__printCalls = 0
    window.print = () => {
      ;(window as unknown as { __printCalls: number }).__printCalls += 1
    }
  })
  await page.getByTestId('chat-print').click()
  await expect
    .poll(() => page.evaluate(() => (window as unknown as { __printCalls: number }).__printCalls))
    .toBe(1)
})

test('A16 · 终态会话：/events 请求数不再增长', async ({ page }) => {
  const eventsRequests: string[] = []
  page.on('request', (req) => {
    if (req.url().includes('/events')) eventsRequests.push(req.url())
  })

  await gotoChat(page, R4A_MAIN)
  await expect(page.locator('[data-testid^="chat-event-"]')).toHaveCount(4)
  const before = eventsRequests.length
  await page.waitForTimeout(6000)
  expect(eventsRequests.length).toBe(before)
})

test('A17 · 写后复核：发送消息后 5s 内出现 GET /chat 或 /events', async ({ page }) => {
  const reads: string[] = []
  page.on('request', (req) => {
    if (req.method() === 'GET' && (req.url().includes('/chat/') || req.url().includes('/events'))) {
      reads.push(req.url())
    }
  })

  await gotoChat(page, R4A_RUNNING)
  const before = reads.length
  await page.getByTestId('chat-composer-input').fill('复核指令')
  await page.getByTestId('chat-composer-send').click()

  await expect
    .poll(() => reads.length, { timeout: 5000 })
    .toBeGreaterThan(before)
})
