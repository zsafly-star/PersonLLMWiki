// PLW 前后端接口客户端（v1.7.0 R1）。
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
  let json: ApiEnvelope<T>
  try {
    json = (await resp.json()) as ApiEnvelope<T>
  } catch {
    throw new Error(`响应解析失败：HTTP ${resp.status}`)
  }
  if (json.code !== 200) {
    throw new Error(json.message || `业务失败：${json.code}`)
  }
  return json.data
}

/** 统一构造写请求的 JSON init，避免各方法重复 headers/body 处理。 */
function jsonInit(method: string, body?: unknown): RequestInit {
  if (body === undefined) return { method }
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

export function apiGet<T>(path: string): Promise<T> {
  return request<T>(path)
}

export function apiPost<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, jsonInit('POST', body))
}

export function apiPut<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, jsonInit('PUT', body))
}

export function apiDelete<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, jsonInit('DELETE', body))
}

export function apiPatch<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, jsonInit('PATCH', body))
}

/** multipart 上传（v1.13.0：文档导入）。不要手动设 Content-Type，让 fetch 带 boundary。 */
export function apiUpload<T>(path: string, form: FormData): Promise<T> {
  return request<T>(path, { method: 'POST', body: form })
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

// ── 文章页增删改查（v1.9.0 P2）──
// 后端端点实测：POST content/folder/document/rename/move，DELETE document?path=
// 返回体：create → {path,name}；rename/move → {path[,old_path]}；save/delete → null

export function saveArticleContent(path: string, content: string): Promise<null> {
  return apiPost<null>('/api/article/content', { path, content })
}

export function renderArticlePreview(content: string): Promise<{ content: string }> {
  return apiPost<{ content: string }>('/api/article/preview', { content })
}

export function createArticleDocument(
  folderPath: string
): Promise<{ path: string; name: string }> {
  return apiPost<{ path: string; name: string }>('/api/article/document', {
    folder_path: folderPath,
  })
}

export function createArticleFolder(
  parentPath: string,
  name: string
): Promise<{ path: string; name: string }> {
  return apiPost<{ path: string; name: string }>('/api/article/folder', {
    parent_path: parentPath,
    name,
  })
}

export function renameArticleNode(
  filePath: string,
  newName: string
): Promise<{ path: string; old_path?: string }> {
  return apiPost<{ path: string; old_path?: string }>('/api/article/rename', {
    file_path: filePath,
    new_name: newName,
  })
}

export function moveArticleNode(
  srcPath: string,
  targetFolder: string
): Promise<{ path: string; old_path?: string }> {
  return apiPost<{ path: string; old_path?: string }>('/api/article/move', {
    src_path: srcPath,
    target_folder: targetFolder,
  })
}

export function deleteArticleNode(path: string): Promise<null> {
  return apiDelete<null>(`/api/article/document?path=${encodeURIComponent(path)}`)
}

// ── 产物（v1.10.0 P4/P5）：三列 = 原始件 / 派生件 / 来源 ──

export interface ArtifactDerived {
  role: string
  path: string
  status: 'pending' | 'ready' | 'failed'
  error: string
  extractor_ver: string
}

export interface ArtifactDetail {
  id: string
  kind: string
  title: string
  author: string
  published_at: string
  /** 派生 markdown 的绝对路径（文章页路由吃绝对路径）；为空表示没有可用派生文章 */
  article_path: string
  provenance: {
    source_uri: string
    method: string
    adapter: string
    adapter_ver: string
    captured_at: string
    /** 来源存活状态（v1.12.0）：alive / dead / unknown / 空=未检查 */
    status: string
    /** 上次检查时间（ISO） */
    last_check: string
  }
  original: { path: string; sha256: string; bytes: number; mime: string }
  derived: ArtifactDerived[]
  dir_path: string
}

export interface WechatImportResult {
  id: string
  title: string
  article_path: string
  article_rel: string
  status: 'ready' | 'failed'
  errors: string[]
}

export function importWechatArticle(url: string): Promise<WechatImportResult> {
  return apiPost<WechatImportResult>('/api/artifact/import/wechat', { url })
}

/** 导入一个网页快照（v1.12.0） */
export function importWebPage(url: string): Promise<WechatImportResult> {
  return apiPost<WechatImportResult>('/api/artifact/import/web', { url })
}

export interface DocumentImportResult extends WechatImportResult {
  kind: 'doc'
  doc_type: 'pdf' | 'docx' | 'xlsx' | 'pptx'
}

/** 导入一个文档产物（PDF / Word / Excel / PPT，v1.13.0） */
export function importDocumentFile(file: File, title?: string): Promise<DocumentImportResult> {
  const form = new FormData()
  form.append('file', file)
  if (title) form.append('title', title)
  return apiUpload<DocumentImportResult>('/api/artifact/import/document', form)
}

/** 复查来源是否还活着（v1.12.0）；只改状态，不动快照 */
export function recheckArtifact(
  id: string
): Promise<{ id: string; status: string; last_check: string }> {
  return apiPost<{ id: string; status: string; last_check: string }>(
    `/api/artifact/${encodeURIComponent(id)}/recheck`
  )
}

// ── 接入插件（v1.14.0）────────────────────────────────────────────────

export interface PluginConfigProp {
  type?: string
  title?: string
  description?: string
  default?: string | number | boolean
  enum?: string[]
  minimum?: number
  maximum?: number
  'x-secret'?: boolean
  'x-has-value'?: boolean
}

export interface PluginInfo {
  id: string
  name: string
  version: string
  description: string
  icon: string
  capabilities: string[]
  builtin: boolean
  entry_type: string
  enabled: boolean
  configured: boolean
  config: Record<string, string | number | boolean | null>
  config_schema: {
    type: string
    properties: Record<string, PluginConfigProp>
    required: string[]
  }
}

export function fetchPlugins(): Promise<{ items: PluginInfo[] }> {
  return apiGet('/api/plugin/list')
}

export function savePluginConfig(
  id: string,
  config: Record<string, unknown>
): Promise<PluginInfo> {
  return apiPut(`/api/plugin/${encodeURIComponent(id)}/config`, config)
}

export function testPlugin(id: string): Promise<{ detail: unknown }> {
  return apiPost(`/api/plugin/${encodeURIComponent(id)}/test`)
}

export interface PluginSyncResult {
  imported: number
  skipped: number
  failed: number
  total: number
  items: unknown[]
}

export function syncPlugin(id: string, payload?: Record<string, unknown>): Promise<PluginSyncResult> {
  return apiPost(`/api/plugin/${encodeURIComponent(id)}/sync`, payload ?? {})
}

export function fetchArtifactList(
  kind?: string
): Promise<{ items: ArtifactDetail[]; total: number }> {
  return apiGet<{ items: ArtifactDetail[]; total: number }>(
    `/api/artifact/list${kind ? `?kind=${encodeURIComponent(kind)}` : ''}`
  )
}

export function reindexArtifacts(): Promise<{
  created: number
  updated: number
  pruned: number
  total: number
}> {
  return apiPost('/api/artifact/reindex', { prune: true })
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
  source?: 'local' | 'common' | string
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

// v1.9.0 P3b：库内（DB）与磁盘（concepts/*.md）对账，供"点数字看差集"
export interface WikiReconcile {
  db_count: number
  file_count: number
  db_only: { slug: string; title: string }[]
  file_only: { slug: string; title: string }[]
}

// v1.9.0 P3d：知识库的两类来源（文章 / 记忆）
export interface WikiSourceArticle {
  title: string
  path: string
  rel: string
  state: 'compiled' | 'stale' | 'new'
  modified: number
  promoted: boolean
}

export interface WikiSourceMemory {
  slug: string
  kind: string
  status: string
  source: string
  created_at: string
}

export interface WikiSources {
  articles: WikiSourceArticle[]
  article_counts: { compiled: number; stale: number; new: number }
  /** 未晋升的记忆条数（知识库不列记忆，只给个数做跳转入口） */
  memory_count: number
}

export function fetchWikiSources(): Promise<WikiSources> {
  return apiGet<WikiSources>('/api/wiki/sources')
}

export function runWikiCompile(incremental = true): Promise<unknown> {
  return apiPost<unknown>('/api/wiki/compile', { incremental })
}

export function fetchWikiReconcile(): Promise<WikiReconcile> {
  return apiGet<WikiReconcile>('/api/wiki/reconcile')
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

// ── 图片页增删（v1.9.0 P2c）──
// 后端：POST /folder（建夹）、DELETE /folder（删夹）、POST /upload（multipart）、
//       POST /delete-images（按相对路径批量删）

export function createPictureFolder(
  parentPath: string,
  name: string,
  icon = 'open_file_folder'
): Promise<{ path: string; name: string }> {
  return apiPost<{ path: string; name: string }>('/api/picture/folder', {
    parent_path: parentPath,
    name,
    icon,
  })
}

export function deletePictureFolder(path: string): Promise<null> {
  return apiDelete<null>('/api/picture/folder', { path })
}

export function deletePictureImages(paths: string[]): Promise<{ deleted: number }> {
  return apiPost<{ deleted: number }>('/api/picture/delete-images', { paths })
}

export function uploadPictureImages(
  targetFolder: string,
  files: File[]
): Promise<{ count: number }> {
  const form = new FormData()
  if (targetFolder) form.append('target_folder', targetFolder)
  for (const f of files) form.append('files', f)
  return apiUpload<{ count: number }>('/api/picture/upload', form)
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
  source?: string
  related_concepts?: { slug: string; title: string }[]
}

export interface MemoryList {
  items: MemoryItem[]
  total: number
  kind: string | null
  status: string | null
}

export function fetchMemoryList(status?: string, limit = 500): Promise<MemoryList> {
  const qs = new URLSearchParams({ limit: String(limit) })
  if (status) qs.set('status', status)
  return apiGet<MemoryList>(`/api/memory/list?${qs.toString()}`)
}

// v1.9.0 P3c：记忆的三个写操作（撤回 / 晋升 / 新增）
export function forgetMemory(slug: string): Promise<{ slug: string; status: string }> {
  return apiPost<{ slug: string; status: string }>('/api/memory/forget', { slug })
}

export interface MemoryOne {
  slug: string
  kind: string
  status: string
  body: string
  source?: string
  created_at?: string
}

export function fetchMemoryOne(slug: string): Promise<MemoryOne> {
  return apiGet<MemoryOne>(`/api/memory/one?slug=${encodeURIComponent(slug)}`)
}

export function promoteMemory(
  slug: string
): Promise<{ status: string; article_path: string; compile: string }> {
  return apiPost<{ status: string; article_path: string; compile: string }>(
    '/api/memory/promote',
    { slug }
  )
}

export function rememberMemory(
  body: string,
  kind = 'other',
  slug?: string
): Promise<{ slug: string; status: string; kind: string }> {
  return apiPost<{ slug: string; status: string; kind: string }>('/api/memory/remember', {
    body,
    kind,
    ...(slug ? { slug } : {}),
  })
}

// ── 能力中心（v1.9.0 P2b）：Skill / MCP 只读清单 ──

export interface SkillItem {
  name: string
  description: string
  version: string
  updated_at: string
  when_to_use: string
  enabled: boolean
  author: string
  maintainer: string
  license: string
  category: string
  tags: string[]
  allowed_tools: string[]
  path: string
  root: string
  root_label: string
  installed: boolean
}

export interface SkillList {
  items: SkillItem[]
  installed: number
  available: number
  roots: { path: string; label: string; installed: boolean }[]
}

export function fetchSkills(): Promise<SkillList> {
  return apiGet<SkillList>('/api/hub/skills')
}

export interface SkillImportResult {
  name: string
  entry: string
  kind: 'dir' | 'file'
  path: string
  files: string[]
  source_url: string
  download_url: string
  imported: boolean
}

export function importSkillByUrl(url: string): Promise<SkillImportResult> {
  return apiPost<SkillImportResult>('/api/hub/skills/import', { url })
}

export interface McpServerItem {
  name: string
  transport: string
  endpoint: string
  source: string
  tools: number | null
  tool_names: string[]
  note: string
  installed: boolean
}

export interface McpServerList {
  items: McpServerItem[]
  installed: number
  available: number
}

export function fetchMcpServers(): Promise<McpServerList> {
  return apiGet<McpServerList>('/api/hub/mcp-servers')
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
  saved_resource_path?: string
  restart_required?: boolean
  data_dir: string
  instance_path: string
  mcp_dir: string
  skills_dir: string
  shared_dir?: string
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

export function savePath(body: {
  resource_path: string
}): Promise<{
  resource_path: string
  active_resource_path?: string
  restart_required?: boolean
  created_dirs: string[]
}> {
  return apiPost<{
    resource_path: string
    active_resource_path?: string
    restart_required?: boolean
    created_dirs: string[]
  }>(
    '/api/settings/path',
    body,
  )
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

// ── 文章（legacy DB 表 /api/articles，与文件型文章两套并存）──

export interface LegacyArticle {
  id: number
  title: string
  content: string
  folder_id: number | null
  created_at: string
  updated_at: string
}

export interface LegacyArticleDraft {
  title: string
  content?: string
  folder_id?: number | null
}

export function fetchLegacyArticles(): Promise<LegacyArticle[]> {
  return apiGet<LegacyArticle[]>('/api/articles')
}

export function createLegacyArticle(body: LegacyArticleDraft): Promise<LegacyArticle> {
  return apiPost<LegacyArticle>('/api/articles', body)
}

export function fetchLegacyArticle(id: number): Promise<LegacyArticle> {
  return apiGet<LegacyArticle>(`/api/articles/${id}`)
}

export function updateLegacyArticle(
  id: number,
  body: Partial<LegacyArticleDraft>
): Promise<LegacyArticle> {
  return apiPut<LegacyArticle>(`/api/articles/${id}`, body)
}

export function deleteLegacyArticle(id: number): Promise<null> {
  return apiDelete<null>(`/api/articles/${id}`)
}

// ── 文章编辑器附件 / 排序 / 目录元信息 / emoji ──

export function saveArticleSortOrder(
  folderPath: string,
  sortOrder: string[]
): Promise<unknown> {
  return apiPost<unknown>('/api/article/sort-order', {
    folder_path: folderPath,
    sort_order: sortOrder,
  })
}

export function initArticlePaths(): Promise<{ article_path: string; img_path: string }> {
  return apiPost<{ article_path: string; img_path: string }>('/api/article/init-paths')
}

export function uploadArticleAttachments(
  files: File[]
): Promise<{ uploaded: string[]; attachments_path: string }> {
  const form = new FormData()
  for (const f of files) form.append('files', f)
  return apiUpload<{ uploaded: string[]; attachments_path: string }>(
    '/api/article/upload-attachment',
    form
  )
}

export interface ArticleAttachmentItem {
  name: string
  size: number
  modified: number
}

export interface ArticleAttachmentList {
  attachments: ArticleAttachmentItem[]
  total: number
  page: number
  page_size: number
}

export function fetchArticleAttachments(
  page = 1,
  pageSize = 20
): Promise<ArticleAttachmentList> {
  const q = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
  return apiGet<ArticleAttachmentList>(`/api/article/attachments?${q.toString()}`)
}

/** 附件下载地址（后端 send_file，非 JSON 载荷，故只给 URL）。 */
export function articleAttachmentUrl(file: string): string {
  return `/api/article/attachment?file=${encodeURIComponent(file)}`
}

export function deleteArticleAttachment(file: string): Promise<null> {
  return apiDelete<null>('/api/article/attachment', { file })
}

/** 文章内图片地址（固定路径 + 查询参数，无 <name> 路径段）。 */
export function articleImageUrl(imagePath: string, img: string): string {
  const q = new URLSearchParams({ image_path: imagePath, img })
  return `/api/article/image/?${q.toString()}`
}

export interface ArticleFolderMeta {
  icon: string
  name: string
  description?: string
}

export function fetchArticleFolderMeta(path: string): Promise<ArticleFolderMeta> {
  return apiGet<ArticleFolderMeta>(
    `/api/article/folder-meta?path=${encodeURIComponent(path)}`
  )
}

export function saveArticleFolderMeta(
  path: string,
  meta: Record<string, unknown>
): Promise<null> {
  return apiPost<null>('/api/article/folder-meta', { path, ...meta })
}

/** emoji 图标地址（后端静态 PNG，非 JSON 载荷）。 */
export function articleEmojiUrl(name: string): string {
  return `/api/article/emoji/${encodeURIComponent(name)}`
}

// ── 知识库（编译状态 / 向量索引 / 查询 / 同步 / 导入）──

export interface WikiCompileStatus {
  running: boolean
  progress: string
  errors: string[]
  completed: number
  total: number
}

export function fetchWikiCompileStatus(): Promise<WikiCompileStatus> {
  return apiGet<WikiCompileStatus>('/api/wiki/status')
}

export interface WikiEmbeddingsStatus {
  indexed_count: number
  index_exists: boolean
  configured: boolean
  model: string | null
  engine: string
}

export function fetchWikiEmbeddingsStatus(): Promise<WikiEmbeddingsStatus> {
  return apiGet<WikiEmbeddingsStatus>('/api/wiki/embeddings/status')
}

export function buildWikiEmbeddings(): Promise<{ message: string }> {
  return apiPost<{ message: string }>('/api/wiki/embeddings/build')
}

export function deleteWikiPage(slug: string): Promise<null> {
  return apiDelete<null>(`/api/wiki/pages/${encodeURIComponent(slug)}`)
}

export function updateWikiPage(
  slug: string,
  payload: { title?: string; summary?: string; body?: string }
): Promise<WikiPageItem> {
  return apiPut<WikiPageItem>(`/api/wiki/pages/${encodeURIComponent(slug)}`, payload)
}

export function fetchWikiIndex(): Promise<{ content: string }> {
  return apiGet<{ content: string }>('/api/wiki/index')
}

export interface WikiQueryResult {
  answer: string
  sources: string[]
}

export function queryWiki(question: string, save = false): Promise<WikiQueryResult> {
  return apiPost<WikiQueryResult>('/api/wiki/query', { question, save })
}

export interface WikiQueryItem {
  slug: string
  title: string
  file: string
}

export function fetchWikiQueries(): Promise<WikiQueryItem[]> {
  return apiGet<WikiQueryItem[]>('/api/wiki/queries')
}

export function fetchWikiQuery(slug: string): Promise<{ slug: string; content: string }> {
  return apiGet<{ slug: string; content: string }>(
    `/api/wiki/queries/${encodeURIComponent(slug)}`
  )
}

export function fetchWikiSyncStatus(): Promise<Record<string, unknown>> {
  return apiGet<Record<string, unknown>>('/api/wiki/sync/status')
}

export function triggerWikiSync(): Promise<Record<string, unknown>> {
  return apiPost<Record<string, unknown>>('/api/wiki/sync')
}

export function submitWikiToPublic(slug: string): Promise<Record<string, unknown>> {
  return apiPost<Record<string, unknown>>('/api/wiki/submit', { slug })
}

export interface SapImportResult {
  total: number
  imported: number
  skipped: number
  errors: number
  dry_run?: boolean
}

export function importSapMaterials(
  body: { db_path?: string; batch?: number; dry_run?: boolean }
): Promise<SapImportResult> {
  return apiPost<SapImportResult>('/api/wiki/import-sap', body)
}

// ── 图片：文件夹图标 ──

export function updatePictureFolderIcon(
  path: string,
  icon: string
): Promise<{ icon: string }> {
  return apiPost<{ icon: string }>('/api/picture/folder-icon', { path, icon })
}

// ── 共享中心（浏览 / 详情 / 安装 / 发布 / 我的）──

export interface SharedItem {
  name: string
  type: string
  version: string
  description: string
  author: string
  source_level: string
  requires_dsh: string
  requires_mcp: string[]
  install: Record<string, unknown>
  manifest: Record<string, unknown>
  path: string
}

export function fetchSharedItems(): Promise<SharedItem[]> {
  return apiGet<SharedItem[]>('/api/shared/items')
}

export function fetchSharedItem(path: string): Promise<SharedItem> {
  return apiGet<SharedItem>(`/api/shared/items/${encodeURIComponent(path)}`)
}

export interface SharedInstallResult {
  installed: boolean
  dest?: string
  patch_path?: string
  name?: string
  url?: string
  message: string
}

export function installSharedItem(path: string): Promise<SharedInstallResult> {
  return apiPost<SharedInstallResult>('/api/shared/install', { path })
}

export interface SharedPublishDraft {
  type: 'skill' | 'agent'
  name: string
  content: string
  description?: string
  version?: string
  author?: string
  source_level?: string
  install?: Record<string, unknown>
}

export interface SharedPublishResult {
  published: boolean
  type: string
  name: string
  path: string
  git: string
  warning?: string
}

export function publishSharedItem(body: SharedPublishDraft): Promise<SharedPublishResult> {
  return apiPost<SharedPublishResult>('/api/shared/publish', body)
}

export function fetchMySharedItems(author?: string): Promise<SharedItem[]> {
  const q = author ? `?author=${encodeURIComponent(author)}` : ''
  return apiGet<SharedItem[]>(`/api/shared/mine${q}`)
}

