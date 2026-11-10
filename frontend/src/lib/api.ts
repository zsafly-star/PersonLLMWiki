// PLW/DSH 前后端接口客户端（v1.7.0 R1）。
// 契约见 contract/api.md §0：HTTP 恒 200，以 data.code 判成败，data 为业务载荷。
export interface ApiEnvelope<T> {
  code: number
  message: string
  data: T
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(path, {
    ...init,
    headers: { Accept: 'application/json', ...(init?.headers ?? {}) },
  })
  if (!resp.ok) {
    throw new Error(`请求失败：HTTP ${resp.status}`)
  }
  const json = (await resp.json()) as ApiEnvelope<T>
  if (json.code !== 200) {
    throw new Error(json.message || `业务失败：${json.code}`)
  }
  return json.data
}

export function apiGet<T>(path: string): Promise<T> {
  return request<T>(path)
}

// ── 文章页契约类型（实测发现，见 contract/api.md §1.2）──

export interface ArticleTreeNode {
  name: string
  path: string
  type: 'folder' | 'file'
  children?: ArticleTreeNode[]
  icon?: string
}

export interface ArticleContent {
  title: string
  // 实测发现：后端已把 markdown 渲染成 HTML（content），原文在 raw
  content: string
  raw: string
  path: string
  modified: number | null
}

export function fetchArticleTree(): Promise<ArticleTreeNode[]> {
  return apiGet<ArticleTreeNode[]>('/api/article/tree')
}

export function fetchArticleContent(path: string): Promise<ArticleContent> {
  return apiGet<ArticleContent>(
    `/api/article/content?path=${encodeURIComponent(path)}`
  )
}
