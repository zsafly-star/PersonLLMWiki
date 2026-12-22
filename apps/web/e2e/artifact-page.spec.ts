import { expect, test } from '@playwright/test'

// v1.11.0 A1–A9：资料空间（产物卡片墙）
// 用离线 html 造一条产物（不走外网），跑完只删派生文章；产物随临时 HOME 丢弃。

const HTML = `<html><body>
<h1 class="rich_media_title" id="activity-name">资料空间 E2E 标题</h1>
<a class="rich_media_meta" id="js_name">E2E 号</a>
<em id="publish_time">2026-11-20</em>
<div class="rich_media_content" id="js_content"><p>正文一段</p></div>
</body></html>`

test('A1–A9 · 资料空间：卡片 / kind 过滤 / 搜索 / 打开文章 / 快照 / 重建索引', async ({
  page,
  request,
}) => {
  const imported = await (
    await request.post('/api/artifact/import/wechat', {
      data: { url: 'https://mp.weixin.qq.com/s/e2e-artifact', html: HTML },
    })
  ).json()
  expect(imported.code).toBe(200)
  const id: string = imported.data.id
  const articlePath: string = imported.data.article_path

  try {
    // A1：接口给了绝对路径
    expect(articlePath).toMatch(/[\\/]resource[\\/]/)

    await page.goto('/app/artifact')
    await page.waitForLoadState('networkidle')

    const card = page.getByTestId(`artifact-card-${id}`)
    await expect(card).toBeVisible()
    await expect(card).toContainText('资料空间 E2E 标题')
    await expect(card).toContainText('公众号')
    await expect(card).toContainText('sha ')
    await expect(card).toContainText('抓取')
    await expect(page.getByTestId('artifact-count')).toContainText('个素材')

    // A7：kind 过滤
    await page.getByTestId('artifact-kind-wechat').click()
    await expect(card).toBeVisible()
    await page.getByTestId('artifact-kind-doc').click()
    await expect(page.getByTestId('artifact-empty')).toBeVisible()
    await page.getByTestId('artifact-kind-all').click()
    await expect(card).toBeVisible()

    // A8：搜索
    await page.getByTestId('artifact-search').fill('不存在的关键字zzz')
    await expect(page.getByTestId('artifact-empty')).toBeVisible()
    await page.getByTestId('artifact-search').fill('资料空间 E2E')
    await expect(card).toBeVisible()

    // A5：打开文章
    await page.getByTestId(`artifact-open-${id}`).click()
    await expect(page).toHaveURL(/\/app\/article\?path=/)
    await expect(page.getByTestId('article-title')).toContainText('资料空间 E2E 标题')

    // A6：快照是 text/plain + attachment
    const snap = await request.get(`/api/artifact/${id}/snapshot`)
    expect(snap.headers()['content-type']).toContain('text/plain')
    expect(snap.headers()['content-disposition']).toContain('attachment')

    // A9：重建索引后卡片仍在（幂等）
    await page.goto('/app/artifact')
    await page.waitForLoadState('networkidle')
    await page.getByTestId('artifact-reindex').click()
    await expect(page.getByTestId(`artifact-card-${id}`)).toBeVisible()
  } finally {
    if (articlePath) {
      // 删派生文章，再把空的「公众号」目录一起删掉：
      // 否则 sample.spec A6「清空文章后显示暂无文章」会被这个目录挡住（它只删自己造的三篇）。
      const folder = articlePath.replace(/[\\/][^\\/]+$/, '')
      await request.delete(`/api/article/document?path=${encodeURIComponent(articlePath)}`)
      if (/[\\/]公众号$/.test(folder)) {
        await request.delete(`/api/article/document?path=${encodeURIComponent(folder)}`)
      }
    }
  }
})

// v1.12.0 A10–A12：网页快照 —— 导入 / 来源状态 / 复查 / 打开派生文章
const WEB_HTML = `<html><head>
<meta property="og:title" content="网页快照 E2E 标题">
<meta property="og:site_name" content="E2E 站点">
</head><body><article>
<h1>网页快照正文</h1>
<p>正文第一段需要足够长，才能越过“可用文本不少于八十个字符”的抽取门槛，
   所以这里多写一些内容，确认网页 adapter 的正文抽取是成功的。</p>
<p>第二段再补几句，让整页文本稳稳超过门槛，不会被误判为抽取失败。</p>
</article><footer>页脚噪音 FOOTERTEXT</footer></body></html>`

test('A10–A12 · 网页快照：导入 / 来源状态 / 复查 / 打开文章', async ({ page, request }) => {
  // 用本机 PLW 自己的 /api 当“被快照的网页”，保证复查一定连通（HEAD 200）
  await page.goto('/app/artifact')
  const origin = new URL(page.url()).origin
  const sourceUrl = `${origin}/api`

  const imported = await (
    await request.post('/api/artifact/import/web', {
      data: { url: sourceUrl, html: WEB_HTML },
    })
  ).json()
  expect(imported.code).toBe(200)
  const id: string = imported.data.id
  const articlePath: string = imported.data.article_path
  const folder = articlePath.replace(/[\\/][^\\/]+$/, '')

  try {
    await page.reload()
    const card = page.getByTestId(`artifact-card-${id}`)
    await expect(card).toBeVisible()
    await expect(card).toContainText('网页快照 E2E 标题')
    await expect(card).toContainText('网页')

    // 来源状态：导入即 alive
    const source = page.getByTestId(`artifact-source-${id}`)
    await expect(source).toContainText('来源有效')

    // 复查（HEAD 本机 /api → 200）后仍是有效
    await page.getByTestId(`artifact-recheck-${id}`).click()
    await expect(source).toContainText('来源有效')

    // 打开派生文章
    await page.getByTestId(`artifact-open-${id}`).click()
    await expect(page).toHaveURL(/\/app\/article\?path=/)
    await expect(page.getByTestId('article-title')).toContainText('网页快照 E2E 标题')

    // 正文里不能出现页脚噪音
    await expect(page.getByTestId('article-prose')).not.toContainText('FOOTERTEXT')
  } finally {
    if (articlePath) {
      await request.delete(`/api/article/document?path=${encodeURIComponent(articlePath)}`)
      if (/[\\/]网页$/.test(folder)) {
        await request.delete(`/api/article/document?path=${encodeURIComponent(folder)}`)
      }
    }
  }
})

// v1.13.0 A13–A15：文档产物（docx）——上传 / 卡片 / 打开文章 / 原件下载
const DOCX_BASE64 =
  'UEsDBBQAAAAIAFZtdF3HHBc8CgAAAAgAAAATAAAAW0NvbnRlbnRfVHlwZXNdLnhtbLMJqSxILda3AwBQSwMEFAAAAAgAVm10XUZID3VEAQAAjAIAABEAAAB3b3JkL2RvY3VtZW50LnhtbJVSzU7CMBy/8xRLH4ACBw8LKxcwHkl8grEVWLKtS1uZ3AA/MEQTTYxR40EkJhzUeDLR11EKewvbbhqjEvHS/v7t//fRj3JlO/CNDqbMI6EFivkCqKBcOTZd4mwFOOSG3A+ZGVugzXlkQsicNg5slicRDuVek9DA5rKkLRgT6kaUOJgxL2wFPiwVCmswsL0QZDJ0FRnSbHoOrmYBUhGKfZvLiKztRQwgGbBB3C7KGYaEkaqjOtXTJu/62IjNju1bYAPbroxSBBCV4WePHjiqlWrG7GQqRrfifiLOhuJ6mNycqz6uu2nK+WqSMcXVnSTOHg7FwfHby77ijidJb5DsHc0upvPL3UX/dPG489obLFPjDV+hFKeqDvrmkoyff9L1ivM7YT56Er3+cg7UXn/Z1qvr/7NN72EFW43UwRXQ76fAx09D71BLAQIUABQAAAAIAFZtdF3HHBc8CgAAAAgAAAATAAAAAAAAAAAAAACAAQAAAABbQ29udGVudF9UeXBlc10ueG1sUEsBAhQAFAAAAAgAVm10XUZID3VEAQAAjAIAABEAAAAAAAAAAAAAAIABOwAAAHdvcmQvZG9jdW1lbnQueG1sUEsFBgAAAAACAAIAgAAAAK4BAAAAAA=='

test('A13–A15 · 文档产物：上传 docx / 卡片 / 打开文章 / 原件', async ({ page, request }) => {
  await page.goto('/app/artifact')

  // 上传是异步的：等接口返回，别立刻查列表（否则会查在写入之前）
  const [resp] = await Promise.all([
    page.waitForResponse((r) => r.url().includes('/api/artifact/import/document')),
    page.setInputFiles('[data-testid="artifact-import-file"]', {
      name: 'E2E 周报.docx',
      mimeType:
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
      buffer: Buffer.from(DOCX_BASE64, 'base64'),
    }),
  ])
  const payload = await resp.json()
  expect(payload.code).toBe(200)

  const id: string = payload.data.id
  const articlePath: string = payload.data.article_path
  const folder = articlePath.replace(/[\\/][^\\/]+$/, '')

  try {
    await page.reload()
    const card = page.getByTestId(`artifact-card-${id}`)
    await expect(card).toBeVisible()
    await expect(card).toContainText('E2E 周报')
    await expect(card).toContainText('文档')

    // 打开派生文章（md 预览）
    await page.getByTestId(`artifact-open-${id}`).click()
    await expect(page).toHaveURL(/\/app\/article\?path=/)
    await expect(page.getByTestId('article-title')).toContainText('E2E 周报')
    await expect(page.getByTestId('article-prose')).toContainText('E2E 周报正文标题')

    // 原件下载：真实 mime + attachment
    const dl = await request.get(`/api/artifact/${id}/original?download=1`)
    expect(dl.headers()['content-type']).toContain('wordprocessingml')
    expect(dl.headers()['content-disposition']).toContain('attachment')

    // 卡片上「预览」入口在
    await page.goto('/app/artifact')
    await expect(page.getByTestId(`artifact-preview-${id}`)).toBeVisible()
  } finally {
    if (articlePath) {
      await request.delete(`/api/article/document?path=${encodeURIComponent(articlePath)}`)
      if (/[\\/]文档$/.test(folder)) {
        await request.delete(`/api/article/document?path=${encodeURIComponent(folder)}`)
      }
    }
  }
})

