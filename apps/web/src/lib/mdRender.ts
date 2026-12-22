// 服务端 Markdown 渲染的浏览器侧封装（v1.10.0 P1）
//
// 渲染真源只有一个：服务端 `POST /api/article/preview`
// （apps/plw/domains/knowledge/article/markdown_service.py）。
// 这里**只做缓存与并发去重**，一行 Markdown 解析都不要写——否则就是第二套渲染器，
// 正是 v1.10.0 要消灭的东西。
import { renderArticlePreview } from '@/lib/api'

const MAX_CACHE = 80

const cache = new Map<string, string>()
const inflight = new Map<string, Promise<string>>()

function put(text: string, html: string): void {
  if (cache.size >= MAX_CACHE) {
    const oldest = cache.keys().next().value
    if (oldest !== undefined) cache.delete(oldest)
  }
  cache.set(text, html)
}

export function renderMd(text: string): Promise<string> {
  const src = text ?? ''
  if (!src) return Promise.resolve('')

  const hit = cache.get(src)
  if (hit !== undefined) {
    // LRU：命中后移到末尾
    cache.delete(src)
    cache.set(src, hit)
    return Promise.resolve(hit)
  }

  const running = inflight.get(src)
  if (running) return running

  const task = renderArticlePreview(src)
    .then((r) => {
      const html = r?.content ?? ''
      put(src, html)
      return html
    })
    .catch(() => '')
    .finally(() => {
      inflight.delete(src)
    })

  inflight.set(src, task)
  return task
}

export function clearMdCache(): void {
  cache.clear()
}
