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

export function apiPut<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'PUT',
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

// ── 图片契约类型（v1.7.0 R2b，见 contract/api.md §1.5）──

export interface PictureTreeNode {
  name: string
  path: string
  type: 'folder' | 'file'
  children?: PictureTreeNode[]
  icon?: string
  size?: number
  modified?: number
}

export interface PictureImage {
  name: string
  path: string
  full_path: string
  size: number
  modified: number
  folder: string
}

export function fetchPictureTree(imagePath?: string): Promise<PictureTreeNode[]> {
  const q = imagePath ? `?image_path=${encodeURIComponent(imagePath)}` : ''
  return apiGet<PictureTreeNode[]>(`/api/picture/tree${q}`)
}

export function fetchPictureImages(imagePath: string): Promise<PictureImage[]> {
  return apiGet<PictureImage[]>(
    `/api/picture/images?image_path=${encodeURIComponent(imagePath)}`
  )
}

export function pictureImageUrl(img: string): string {
  return `/api/picture/image?img=${encodeURIComponent(img)}`
}

// ── 待办契约类型（v1.7.0 R2b，见 contract/api.md §1.6）──

export interface TodoItem {
  id: number
  title: string
  done: boolean
  priority: string
  related_slug: string | null
  source: string
  status: string
  created_at: string
  updated_at: string
}

export function fetchTodos(): Promise<TodoItem[]> {
  return apiGet<TodoItem[]>('/api/todos')
}

export function createTodo(title: string): Promise<TodoItem> {
  return apiPost<TodoItem>('/api/todos', { title })
}

export function updateTodo(id: number, patch: { done?: boolean }): Promise<TodoItem> {
  return apiPut<TodoItem>(`/api/todos/${id}`, patch)
}

export function deleteTodo(id: number): Promise<null> {
  return apiDelete<null>(`/api/todos/${id}`)
}

export function clearDoneTodos(): Promise<null> {
  return apiPost<null>('/api/todos/clear-done')
}

// ── 自动化契约类型（v1.7.0 R2b，见 contract/api.md §1.7）──

export interface AutomationTask {
  id: number
  name: string
  prompt: string
  mcp_servers: string
  cron_expression: string
  schedule_config: string
  start_date: string | null
  end_date: string | null
  is_active: boolean
  last_run: string | null
  last_result: string
  created_at: string | null
  updated_at: string | null
}

export function fetchAutomationTasks(): Promise<AutomationTask[]> {
  return apiGet<AutomationTask[]>('/api/automation/tasks')
}

export function toggleAutomationTask(id: number): Promise<AutomationTask> {
  return apiPost<AutomationTask>(`/api/automation/tasks/${id}/toggle`)
}

// ── 记忆契约类型（v1.7.0 R2b，见 contract/api.md §1.4）──

export interface MemoryItem {
  slug: string
  kind: string
  status: string
  summary: string
  body: string
  body_length: number
  created_at: string
}

export interface MemoryList {
  items: MemoryItem[]
  total: number
  kind: string | null
  status: string | null
}

export function fetchMemoryList(): Promise<MemoryList> {
  return apiGet<MemoryList>('/api/memory/list')
}

// ── 角色契约类型（v1.7.0 R2b，走 traveler-svc，见 contract/api.md §2）──

export interface RoleItem {
  id: string
  name: string
  prompt: string
  can_read: string[]
  can_write: string[]
  forbidden: string[]
  skills_allowed: string[]
}

export function fetchRoles(): Promise<RoleItem[]> {
  return apiGet<RoleItem[]>('/api/traveler/roles')
}

// ── 需求契约类型（v1.7.0 R2b，走 traveler-svc，见 contract/api.md §2）──

export interface DemandItem {
  id: string
  project: string
  title: string
  status: string
  created_at: string
  source: string
  body: string
  tickets: string[]
}

export function fetchDemands(): Promise<DemandItem[]> {
  return apiGet<DemandItem[]>('/api/traveler/demands')
}

// ── 工单契约类型（v1.7.0 R3a，走 traveler-svc，见 contract/api.md §2.3；字段按 §15.3 实核）──

export interface TicketRow {
  id: string
  demand: string
  title: string
  project: string
  route: string
  route_version: number | string
  status: string
  current_step: string
  workspace: string
  created_at: string
  finished_at: string
  stage: string
  stage_label: string
  stage_since: string
  need_human?: boolean
}

export interface TicketList {
  items: TicketRow[]
}

export interface TicketStep {
  id: string
  type?: string
  role?: string
  exit?: string
  gate?: string[]
  optional?: boolean
  on?: Record<string, string>
}

export interface TicketRoute {
  route: string
  version: number | string
  title?: string
  workspace_required?: boolean
  plan?: string[]
  allowed?: string[]
  steps?: TicketStep[]
}

export interface TicketDemand {
  id: string
  title?: string
  project?: string
  status?: string
  body?: string
  tickets?: string[]
}

export interface TicketChat {
  id: string
  step?: string
  status?: string
  verdict?: string
  role_id?: string
  [key: string]: unknown
}

export interface TicketDetail {
  ticket: Record<string, unknown>
  route: TicketRoute | null
  demand: TicketDemand | null
  chats: TicketChat[]
  awaiting_human: AwaitingHuman | null
  stage: string
  stage_label: string
  stage_since: string
  plan_path: string[]
  actual_path: string[]
  deviations: unknown[]
}

export function fetchTickets(stage?: string): Promise<TicketList> {
  const q = stage ? `?stage=${encodeURIComponent(stage)}&limit=200` : '?limit=200'
  return apiGet<TicketList>(`/api/traveler/tickets${q}`)
}

export function fetchTicketDetail(id: string): Promise<TicketDetail> {
  return apiGet<TicketDetail>(`/api/traveler/tickets/${encodeURIComponent(id)}`)
}

// ── R3b 写操作 + 事件流（v1.7.0，见 contract/api.md §2.3 与 §16.3）──

export interface ChatEvent {
  seq: number
  type: string
  payload: Record<string, unknown>
  ts: string
}

export interface AwaitingHuman {
  step: string
  chat_id: string
  verdict: string
  since: string
  attention_id: string
  question: string
  options: string[]
}

export interface TicketMessageAck {
  chat_id: string
  seq: number
  job_id: string
  queued: boolean
}

// 写操作返回后端落盘后的 ticket（message 例外：返回 {chat_id, seq, job_id, queued}）
export function startTicket(id: string): Promise<Record<string, unknown>> {
  return apiPost<Record<string, unknown>>(
    `/api/traveler/tickets/${encodeURIComponent(id)}/start`
  )
}

export function resumeTicket(id: string): Promise<Record<string, unknown>> {
  return apiPost<Record<string, unknown>>(
    `/api/traveler/tickets/${encodeURIComponent(id)}/resume`
  )
}

export function cancelTicket(id: string): Promise<Record<string, unknown>> {
  return apiPost<Record<string, unknown>>(
    `/api/traveler/tickets/${encodeURIComponent(id)}/cancel`
  )
}

export function skipTicketStep(
  id: string,
  step: string,
  reason: string
): Promise<Record<string, unknown>> {
  return apiPost<Record<string, unknown>>(
    `/api/traveler/tickets/${encodeURIComponent(id)}/step/${encodeURIComponent(step)}/skip`,
    { reason }
  )
}

export function decideTicketStep(
  id: string,
  step: string,
  body: { action: string; reason?: string; target?: string; note?: string }
): Promise<Record<string, unknown>> {
  return apiPost<Record<string, unknown>>(
    `/api/traveler/tickets/${encodeURIComponent(id)}/step/${encodeURIComponent(step)}/decide`,
    body
  )
}

export function sendTicketMessage(
  id: string,
  text: string
): Promise<TicketMessageAck> {
  return apiPost<TicketMessageAck>(
    `/api/traveler/tickets/${encodeURIComponent(id)}/message`,
    { text }
  )
}

export function fetchChatEvents(
  chatId: string,
  afterSeq?: number,
  limit = 100
): Promise<ChatEvent[]> {
  const q = new URLSearchParams({ limit: String(limit) })
  if (afterSeq != null && afterSeq > 0) q.set('after_seq', String(afterSeq))
  return apiGet<ChatEvent[]>(
    `/api/traveler/chats/${encodeURIComponent(chatId)}/events?${q.toString()}`
  )
}

// ── R4a 会话详情契约（v1.7.0，见 contract/api.md §17）──

export interface ChatDetail {
  id: string
  ticket_id: string | null
  project: string | null
  parent_id: string | null
  step: string | null
  role_id: string | null
  dsh_session_id: string | null
  status: string
  verdict: string | null
  verdict_raw: string | null
  code: string | null
  started_at: string | null
  finished_at: string | null
  tokens_in: number
  tokens_out: number
}

export interface ChatSummaryRow {
  id: string
  step: string
  round: number
  status: string
  verdict: string | null
  role: string
  started_at: string | null
  finished_at: string | null
  duration_ms: number | null
  tokens_in: number
  tokens_out: number
  tokens_total: number
  tools_count: number
  conclusion: string
  evidence: string[]
}

export interface TicketSummary {
  ticket: {
    id: string
    status: string
    stage: string
    stage_label: string
    stage_since: string
    current_step: string
    route: string
    route_version: number | string
    workspace: string
  }
  steps: { id: string; type: string }[]
  chats: ChatSummaryRow[]
  summary: {
    total_ms: number | null
    tokens_total: number
    tools_total: number
    deviations_count: number
    rework_count: number
    verifier: string
  }
}

export function fetchChatDetail(chatId: string): Promise<ChatDetail> {
  return apiGet<ChatDetail>(`/api/traveler/chat/${encodeURIComponent(chatId)}`)
}

export function fetchTicketSummary(ticketId: string): Promise<TicketSummary> {
  return apiGet<TicketSummary>(
    `/api/traveler/tickets/${encodeURIComponent(ticketId)}/summary`
  )
}

// ── 工艺路线 / 会话总览契约（v1.7.0 R5c-2 只读，走 traveler-svc，见 contract/api.md §2.3）──

export interface RouteStep {
  id: string
  type?: string
  role?: string
  actor?: string
  exit?: string
  gate?: string[]
  optional?: boolean
  on?: Record<string, string>
  [key: string]: unknown
}

export interface RouteItem {
  key: string
  title: string
  version: number | string
  workspace_required: boolean
  steps: RouteStep[]
  valid: boolean
  error_code: string | null
  error_detail: string | null
}

export interface ChatRow {
  id: string
  ticket_id: string | null
  project: string | null
  step: string
  round: number
  role_id: string
  role_name: string
  status: string
  verdict: string | null
  conclusion: string | null
  tokens_total: number
  duration_ms: number | null
  started_at: string
  finished_at: string
  attention: boolean
}

export interface ChatList {
  total: number
  rows: ChatRow[]
}

export function fetchRoutes(): Promise<RouteItem[]> {
  return apiGet<RouteItem[]>('/api/traveler/routes')
}

export function fetchChats(params?: {
  status?: string
  step?: string
  role?: string
}): Promise<ChatList> {
  const q = new URLSearchParams()
  if (params?.status) q.set('status', params.status)
  if (params?.step) q.set('step', params.step)
  if (params?.role) q.set('role', params.role)
  const qs = q.toString()
  return apiGet<ChatList>(`/api/traveler/chats${qs ? `?${qs}` : ''}`)
}

// ── 设置契约类型（v1.7.0 R5a，见 contract/api.md §1.9 实测发现）──

export interface VersionInfo {
  current: string
  python_version: string
  python_path: string
  mode: string
  versions_url: string
  can_online_update: boolean
  dependencies: Record<string, boolean>
  disk: { total_mb: number; free_mb: number } | null
  data_writable: boolean | null
  project_root: string
  mcp_services: { name: string; has_config: boolean }[]
}

export interface PathInfo {
  resource_path: string
  data_dir: string
  instance_path: string
  mcp_dir: string
  skills_dir: string
}

export interface LlmProviders {
  providers: string[]
  models: Record<string, string[]>
}

export interface LlmConfig {
  id: number
  provider: string
  name: string
  api_key: string
  base_url: string
  model: string
  is_active: boolean
  created_at: string | null
  updated_at: string | null
}

export interface EmbeddingConfig {
  id: number
  api_key: string
  base_url: string
  model: string
  is_active: boolean
}

export interface DshInfo {
  config: Record<string, unknown>
  status: Record<string, unknown>
}

export interface LlmTestResult {
  success: boolean
  message: string
}

export function fetchVersion(): Promise<VersionInfo> {
  return apiGet<VersionInfo>('/api/settings/version')
}

export function fetchPath(): Promise<PathInfo> {
  return apiGet<PathInfo>('/api/settings/path')
}

export function fetchLlmProviders(): Promise<LlmProviders> {
  return apiGet<LlmProviders>('/api/llm/providers')
}

export function fetchLlmConfigs(): Promise<LlmConfig[]> {
  return apiGet<LlmConfig[]>('/api/llm/configs')
}

export function createLlmConfig(body: {
  provider: string
  name: string
  api_key: string
  base_url: string
  model: string
  is_active: boolean
}): Promise<LlmConfig> {
  return apiPost<LlmConfig>('/api/llm/configs', body)
}

export function updateLlmConfig(
  id: number,
  body: Partial<{
    provider: string
    name: string
    api_key: string
    base_url: string
    model: string
    is_active: boolean
  }>
): Promise<LlmConfig> {
  return apiPut<LlmConfig>(`/api/llm/configs/${id}`, body)
}

export function deleteLlmConfig(id: number): Promise<null> {
  return apiDelete<null>(`/api/llm/configs/${id}`)
}

export function testLlmConfig(id: number): Promise<LlmTestResult> {
  return apiPost<LlmTestResult>(`/api/llm/configs/${id}/test`)
}

export function fetchEmbeddingConfig(): Promise<EmbeddingConfig | null> {
  return apiGet<EmbeddingConfig | null>('/api/embedding/config')
}

export function saveEmbeddingConfig(body: {
  api_key: string
  base_url: string
  model: string
  is_active: boolean
}): Promise<EmbeddingConfig> {
  return apiPost<EmbeddingConfig>('/api/embedding/config', body)
}

export function testEmbedding(): Promise<LlmTestResult> {
  return apiPost<LlmTestResult>('/api/embedding/test')
}

export function fetchDsh(): Promise<DshInfo> {
  return apiGet<DshInfo>('/api/settings/dsh')
}
