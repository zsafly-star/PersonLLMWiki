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

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

export function apiDelete<T>(path: string): Promise<T> {
  return request<T>(path, { method: 'DELETE' })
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

// ── 知识库契约类型（v1.7.0 R2a，见 contract/api.md §wiki）──

export interface WikiStats {
  db_pages: number
  pending_candidates: number
  local_concepts: number
  common_concepts: number
}

export interface WikiPageItem {
  id: number
  title: string
  slug: string
  kind: string
  summary: string
  body: string
  sources: string[]
  confidence: number
  links: string[]
  provenance_refs: string[]
  review_status: string
  author: string
  created_at: string | null
  updated_at: string | null
  source?: string
}

export interface WikiGraphNode {
  id: string
  label: string
  kind: string
  size: number
  source: string
}

export interface WikiGraphEdge {
  source: string
  target: string
}

export interface WikiGraph {
  nodes: WikiGraphNode[]
  edges: WikiGraphEdge[]
}

export function fetchWikiStats(): Promise<WikiStats> {
  return apiGet<WikiStats>('/api/wiki/stats')
}

export function fetchWikiPages(): Promise<WikiPageItem[]> {
  return apiGet<WikiPageItem[]>('/api/wiki/pages')
}

export function fetchWikiPage(slug: string): Promise<WikiPageItem> {
  return apiGet<WikiPageItem>(`/api/wiki/pages/${encodeURIComponent(slug)}`)
}

export function fetchWikiCandidates(): Promise<WikiPageItem[]> {
  return apiGet<WikiPageItem[]>('/api/wiki/candidates')
}

export function approveWikiCandidate(id: number): Promise<WikiPageItem> {
  return apiPost<WikiPageItem>(`/api/wiki/candidates/${id}/approve`)
}

export function rejectWikiCandidate(id: number): Promise<null> {
  return apiDelete<null>(`/api/wiki/candidates/${id}/reject`)
}

export function fetchWikiGraph(): Promise<WikiGraph> {
  return apiGet<WikiGraph>('/api/wiki/graph')
}
