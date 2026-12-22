import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { cn } from '@/lib/utils'
import {
  approveWikiCandidate,
  buildWikiEmbeddings,
  deleteWikiPage,
  fetchArticleContent,
  fetchWikiCandidates,
  fetchWikiCompileStatus,
  fetchWikiEmbeddingsStatus,
  fetchWikiGraph,
  fetchWikiIndex,
  fetchWikiPage,
  fetchWikiPages,
  fetchWikiQueries,
  fetchWikiQuery,
  fetchWikiReconcile,
  fetchWikiSources,
  fetchWikiStats,
  queryWiki,
  rejectWikiCandidate,
  runWikiCompile,
  updateWikiPage,
  type WikiCompileStatus,
  type WikiEmbeddingsStatus,
  type WikiGraph,
  type WikiPageItem,
  type WikiQueryItem,
  type WikiQueryResult,
  type WikiReconcile,
  type WikiSources,
  type WikiStats,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import StarGraph from '@/components/StarGraph'
import ServerMarkdown from '@/components/ServerMarkdown'
import SidePanel from '@/components/composed/SidePanel'
import ListRow from '@/components/composed/ListRow'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui/tabs'

function fmtDate(iso: string | null): string {
  return iso ? iso.slice(0, 10) : '—'
}

function StatCard({
  label,
  value,
  testid,
  hint,
  muted,
  onClick,
}: {
  label: string
  value: number
  testid: string
  hint?: string
  muted?: boolean
  onClick?: () => void
}) {
  return (
    <Card
      data-testid={`${testid}-card`}
      onClick={onClick}
      className={cn(
        'p-4',
        onClick && 'cursor-pointer transition-colors hover:bg-accent/50',
        muted && 'opacity-60'
      )}
    >
      <p className="text-sm text-muted-foreground">{label}</p>
      <p data-testid={testid} className="mt-1 text-2xl font-semibold">
        {value}
      </p>
      {hint && <p className="mt-1 text-[11px] text-muted-foreground">{hint}</p>}
    </Card>
  )
}

// 来源条目：知识库只列文章；`_promoted/*` 的文章出身是"记忆"
type SourceEntry = {
  type: 'article' | 'memory-origin'
  key: string
  title: string
  subtitle: string
  path?: string
  slug?: string
  state?: string
}

const SOURCE_KIND_OPTIONS: ['all' | 'pending' | 'compiled', string][] = [
  ['all', '全部'],
  ['pending', '待编译'],
  ['compiled', '已编译'],
]

function sourceStateMeta(state?: string): { label: string; className: string } {
  if (state === 'compiled') {
    return {
      label: '已编译',
      className: 'border-emerald-500/60 bg-emerald-500/10 text-emerald-700',
    }
  }
  if (state === 'stale') {
    return {
      label: '待重编',
      className: 'border-amber-500/60 bg-amber-500/10 text-amber-700',
    }
  }
  return {
    label: '未编译',
    className: 'border-orange-500/60 bg-orange-500/10 text-orange-700',
  }
}

type WikiTab = 'approved' | 'candidates' | 'qa' | 'sources' | 'graph'

export default function WikiPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const navigate = useNavigate()
  const selectedSlug = searchParams.get('slug')

  const [tab, setTab] = useState<WikiTab>('approved')
  const [search, setSearch] = useState('')

  const [stats, setStats] = useState<WikiStats | null>(null)
  const [pages, setPages] = useState<WikiPageItem[]>([])
  const [pagesError, setPagesError] = useState<string | null>(null)
  const [detail, setDetail] = useState<WikiPageItem | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState<string | null>(null)
  const [candidates, setCandidates] = useState<WikiPageItem[]>([])
  const [candidatesLoading, setCandidatesLoading] = useState(true)
  const [candidatesError, setCandidatesError] = useState<string | null>(null)

  // P3d：来源（文章 + 记忆）——概念的上游
  const [sources, setSources] = useState<WikiSources | null>(null)
  const [sourcesLoading, setSourcesLoading] = useState(false)
  const [sourcesError, setSourcesError] = useState<string | null>(null)
  const [sourceSel, setSourceSel] = useState<SourceEntry | null>(null)
  const [sourceSearch, setSourceSearch] = useState('')
  const [sourceKind, setSourceKind] = useState<'all' | 'pending' | 'compiled'>('all')
  const [sourceDetail, setSourceDetail] = useState<{ text: string; meta?: Record<string, string> } | null>(null)
  const [sourceDetailLoading, setSourceDetailLoading] = useState(false)
  const [compiling, setCompiling] = useState(false)
  const [compileStatus, setCompileStatus] = useState<WikiCompileStatus | null>(null)
  const [compileErrorMsg, setCompileErrorMsg] = useState<string | null>(null)
  const [compileNotice, setCompileNotice] = useState<string | null>(null)
  const [compileBannerClosed, setCompileBannerClosed] = useState(false)

  // 知识问答
  const [question, setQuestion] = useState('')
  const [qaSave, setQaSave] = useState(false)
  const [qaLoading, setQaLoading] = useState(false)
  const [qaError, setQaError] = useState<string | null>(null)
  const [qaResult, setQaResult] = useState<WikiQueryResult | null>(null)
  const [qaHistory, setQaHistory] = useState<WikiQueryItem[]>([])
  const [qaHistoryLoading, setQaHistoryLoading] = useState(false)
  const [qaHistoryError, setQaHistoryError] = useState<string | null>(null)
  const [qaSavedView, setQaSavedView] = useState<{ slug: string; content: string } | null>(null)
  const [qaSavedLoading, setQaSavedLoading] = useState<string | null>(null)

  // 概念编辑 / 删除
  const [editOpen, setEditOpen] = useState(false)
  const [editTitle, setEditTitle] = useState('')
  const [editSummary, setEditSummary] = useState('')
  const [editBody, setEditBody] = useState('')
  const [editSaving, setEditSaving] = useState(false)
  const [editError, setEditError] = useState<string | null>(null)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)

  // 索引目录 / 向量索引
  const [indexOpen, setIndexOpen] = useState(false)
  const [indexLoading, setIndexLoading] = useState(false)
  const [indexError, setIndexError] = useState<string | null>(null)
  const [indexContent, setIndexContent] = useState('')
  const [embOpen, setEmbOpen] = useState(false)
  const [embLoading, setEmbLoading] = useState(false)
  const [embError, setEmbError] = useState<string | null>(null)
  const [embStatus, setEmbStatus] = useState<WikiEmbeddingsStatus | null>(null)
  const [embBuilding, setEmbBuilding] = useState(false)
  const [embMessage, setEmbMessage] = useState<string | null>(null)

  const [graph, setGraph] = useState<WikiGraph | null>(null)
  const [graphLoading, setGraphLoading] = useState(false)
  const [graphScope, setGraphScope] = useState<'all' | 'seed'>('all')
  const [graphSeed, setGraphSeed] = useState<string | null>(null)
  const [graphMemory, setGraphMemory] = useState(false)
  const [graphEpoch, setGraphEpoch] = useState(0)

  // P3b：库内 vs 磁盘对账
  const [reconcile, setReconcile] = useState<WikiReconcile | null>(null)
  const [reconcileOpen, setReconcileOpen] = useState(false)
  const [reconcileFailed, setReconcileFailed] = useState(false)
  const [compileOpen, setCompileOpen] = useState(false)

  function refreshCandidates() {
    setCandidatesLoading(true)
    setCandidatesError(null)
    fetchWikiCandidates()
      .then((c) => setCandidates(c))
      .catch(() => setCandidatesError('加载候选失败'))
      .finally(() => setCandidatesLoading(false))
  }

  useEffect(() => {
    fetchWikiStats().then(setStats).catch(() => {})
    fetchWikiPages()
      .then(setPages)
      .catch(() => setPagesError('加载概念列表失败'))
    refreshCandidates()
    fetchWikiCompileStatus()
      .then((st) => {
        setCompileStatus(st)
        if (st.running) setCompiling(true)
      })
      .catch(() => {})
  }, [])

  // 星链图懒加载：只在第一次打开"星链" tab 时拉一次全图（后续过滤都在前端做）。
  // 注意：依赖里不要放 graphLoading —— setState 会触发 cleanup，cancelled 一置真，
  // 回包就被丢掉，graph 永远是 null（踩过一次）。
  const graphFetchStarted = useRef(false)
  useEffect(() => {
    if (tab !== 'graph' || graph || graphFetchStarted.current) return
    graphFetchStarted.current = true
    let cancelled = false
    setGraphLoading(true)
    fetchWikiGraph()
      .then((g) => {
        if (!cancelled) setGraph(g)
      })
      .catch(() => {
        if (!cancelled) graphFetchStarted.current = false
      })
      .finally(() => {
        if (!cancelled) setGraphLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [tab, graph])

  useEffect(() => {
    if (!selectedSlug) {
      setDetail(null)
      setDetailError(null)
      return
    }
    let cancelled = false
    setDetailLoading(true)
    setDetailError(null)
    fetchWikiPage(selectedSlug)
      .then((d) => {
        if (!cancelled) setDetail(d)
      })
      .catch(() => {
        if (!cancelled) setDetailError('加载概念失败')
      })
      .finally(() => {
        if (!cancelled) setDetailLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [selectedSlug])

  const reloadSources = useCallback(async () => {
    setSourcesLoading(true)
    setSourcesError(null)
    try {
      setSources(await fetchWikiSources())
    } catch {
      setSources(null)
      setSourcesError('加载来源失败')
    } finally {
      setSourcesLoading(false)
    }
  }, [])

  // 来源是漏斗第一层，进页面就拉（不放到 tab 切换里，避免首屏数字空着）
  useEffect(() => {
    reloadSources()
  }, [reloadSources])

  // 编译进行中：每秒轮询进度；从 running 变成结束时刷新候选 / 来源 / 概念列表
  const prevCompileRunning = useRef(false)
  useEffect(() => {
    if (!compileStatus?.running) return
    const timer = window.setInterval(() => {
      fetchWikiCompileStatus()
        .then(setCompileStatus)
        .catch(() => {})
    }, 1000)
    return () => window.clearInterval(timer)
  }, [compileStatus?.running])

  useEffect(() => {
    const running = Boolean(compileStatus?.running)
    const ended = prevCompileRunning.current && !running
    prevCompileRunning.current = running
    if (running) {
      setCompileNotice(null)
      setCompileBannerClosed(false)
      return
    }
    if (!ended) return
    setCompiling(false)
    refreshCandidatesAndStats().catch(() => {})
    reloadSources()
    fetchWikiPages()
      .then(setPages)
      .catch(() => {})
    const errors = compileStatus?.errors ?? []
    if (errors.length === 0 && compileStatus?.progress) {
      setCompileBannerClosed(false)
      setCompileNotice(compileStatus.progress)
      const timer = window.setTimeout(() => setCompileNotice(null), 4000)
      return () => window.clearTimeout(timer)
    }
  }, [compileStatus, reloadSources])

  const loadQaHistory = useCallback(async () => {
    setQaHistoryLoading(true)
    setQaHistoryError(null)
    try {
      setQaHistory(await fetchWikiQueries())
    } catch {
      setQaHistoryError('加载历史提问失败')
    } finally {
      setQaHistoryLoading(false)
    }
  }, [])

  useEffect(() => {
    if (tab === 'qa') void loadQaHistory()
  }, [tab, loadQaHistory])

  // 选中的来源 → 拉文章正文
  useEffect(() => {
    if (!sourceSel?.path) {
      setSourceDetail(null)
      return
    }
    let cancelled = false
    setSourceDetailLoading(true)
    fetchArticleContent(sourceSel.path)
      .then((r) => {
        // content 是渲染后的 HTML；这里统一用 raw 走 ReactMarkdown
        if (!cancelled) setSourceDetail({ text: r.raw ?? '' })
      })
      .catch(() => {
        if (!cancelled) setSourceDetail(null)
      })
      .finally(() => {
        if (!cancelled) setSourceDetailLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [sourceSel])

  async function refreshCandidatesAndStats() {
    const [c, s] = await Promise.all([fetchWikiCandidates(), fetchWikiStats()])
    setCandidates(c)
    setStats(s)
  }

  async function handleApprove(id: number) {
    await approveWikiCandidate(id)
    await refreshCandidatesAndStats()
  }

  async function handleReject(id: number) {
    await rejectWikiCandidate(id)
    await refreshCandidatesAndStats()
  }

  // 来源链路：文章 → 编译 → 候选；记忆 → 晋升（落成 _promoted 文章）→ 编译 → 候选
  async function handleCompile() {
    setCompiling(true)
    setCompileErrorMsg(null)
    setCompileNotice(null)
    setCompileBannerClosed(false)
    try {
      await runWikiCompile(true)
      const st = await fetchWikiCompileStatus()
      setCompileStatus(st)
      if (!st.running) setCompiling(false)
    } catch (err) {
      setCompiling(false)
      setCompileErrorMsg(err instanceof Error ? err.message : '编译启动失败')
    } finally {
      setCompileOpen(false)
    }
  }

  function openEdit() {
    if (!detail) return
    setEditTitle(detail.title)
    setEditSummary(detail.summary)
    setEditBody(detail.body)
    setEditError(null)
    setEditOpen(true)
  }

  async function handleSaveEdit() {
    if (!detail) return
    if (!editTitle.trim()) {
      setEditError('标题不能为空')
      return
    }
    setEditSaving(true)
    setEditError(null)
    try {
      const updated = await updateWikiPage(detail.slug, {
        title: editTitle,
        summary: editSummary,
        body: editBody,
      })
      setDetail(updated)
      setPages((prev) => prev.map((p) => (p.slug === updated.slug ? { ...p, ...updated } : p)))
      setEditOpen(false)
      fetchWikiStats().then(setStats).catch(() => {})
    } catch (err) {
      setEditError(err instanceof Error ? err.message : '保存失败')
    } finally {
      setEditSaving(false)
    }
  }

  async function handleDelete() {
    if (!detail) return
    const slug = detail.slug
    setDeleting(true)
    setDeleteError(null)
    try {
      await deleteWikiPage(slug)
      setDeleteOpen(false)
      setDetail(null)
      setSearchParams({})
      setPages((prev) => prev.filter((p) => p.slug !== slug))
      setGraph(null)
      graphFetchStarted.current = false
      fetchWikiStats().then(setStats).catch(() => {})
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : '删除失败')
    } finally {
      setDeleting(false)
    }
  }

  async function handleAsk(e?: FormEvent) {
    e?.preventDefault()
    const q = question.trim()
    if (!q) return
    setQaLoading(true)
    setQaError(null)
    setQaSavedView(null)
    try {
      const r = await queryWiki(q, qaSave)
      setQaResult(r)
      if (qaSave) void loadQaHistory()
    } catch (err) {
      setQaError(err instanceof Error ? err.message : '提问失败')
    } finally {
      setQaLoading(false)
    }
  }

  async function openSavedQuery(q: WikiQueryItem) {
    setQaSavedLoading(q.slug)
    setQaError(null)
    setQaResult(null)
    try {
      setQaSavedView(await fetchWikiQuery(q.slug))
    } catch (err) {
      setQaError(err instanceof Error ? err.message : '加载历史提问失败')
    } finally {
      setQaSavedLoading(null)
    }
  }

  async function loadIndexContent() {
    setIndexLoading(true)
    setIndexError(null)
    try {
      const r = await fetchWikiIndex()
      setIndexContent(r.content ?? '')
    } catch (err) {
      setIndexContent('')
      setIndexError(err instanceof Error ? err.message : '加载索引失败')
    } finally {
      setIndexLoading(false)
    }
  }

  function openIndex() {
    setIndexOpen(true)
    void loadIndexContent()
  }

  async function loadEmbStatus() {
    setEmbLoading(true)
    setEmbError(null)
    try {
      setEmbStatus(await fetchWikiEmbeddingsStatus())
    } catch (err) {
      setEmbError(err instanceof Error ? err.message : '加载向量索引状态失败')
    } finally {
      setEmbLoading(false)
    }
  }

  function openEmbeddings() {
    setEmbOpen(true)
    setEmbMessage(null)
    void loadEmbStatus()
  }

  async function handleBuildEmbeddings() {
    setEmbBuilding(true)
    setEmbError(null)
    setEmbMessage(null)
    try {
      const r = await buildWikiEmbeddings()
      setEmbMessage(r.message || '已启动向量索引构建')
    } catch (err) {
      setEmbError(err instanceof Error ? err.message : '启动失败')
    } finally {
      setEmbBuilding(false)
    }
  }

  async function openReconcile() {
    setReconcileOpen(true)
    if (reconcile) return
    try {
      setReconcile(await fetchWikiReconcile())
    } catch {
      setReconcile(null)
      setReconcileFailed(true)
    }
  }

  function handleGraphSelect(slug: string, kind: string) {
    // 记忆节点没有概念详情页，点了不跳
    if (kind === 'memory') return
    setTab('approved')
    setSearchParams({ slug })
  }

  const slugToTitle = useMemo(() => {
    const map: Record<string, string> = {}
    for (const p of pages) map[p.slug] = p.title
    return map
  }, [pages])

  const filteredPages = pages.filter((p) =>
    p.title.toLowerCase().includes(search.trim().toLowerCase())
  )

  // 来源统一列表（知识库只认文章；记忆靠晋升变成 `_promoted/*.md` 才进来）
  const sourceEntries = useMemo<SourceEntry[]>(() => {
    return (sources?.articles ?? []).map((a) => ({
      type: a.promoted ? ('memory-origin' as const) : ('article' as const),
      key: `a:${a.rel}`,
      title: a.title,
      subtitle: a.rel,
      path: a.path,
      state: a.state,
    }))
  }, [sources])

  const filteredSources = useMemo(() => {
    const kw = sourceSearch.trim().toLowerCase()
    return sourceEntries.filter((s) => {
      if (sourceKind === 'pending' && s.state === 'compiled') return false
      if (sourceKind === 'compiled' && s.state !== 'compiled') return false
      if (!kw) return true
      return (
        s.title.toLowerCase().includes(kw) || (s.subtitle ?? '').toLowerCase().includes(kw)
      )
    })
  }, [sourceEntries, sourceKind, sourceSearch])

  // 星链图视图：过滤记忆 → 可选"只看当前概念两跳内" → 超过上限按度数截断
  const effectiveSeed = graphSeed ?? selectedSlug

  const graphView = useMemo(() => {
    const empty = { nodes: [] as WikiGraph['nodes'], edges: [] as WikiGraph['edges'], hidden: 0 }
    if (!graph) return empty

    let nodes: WikiGraph['nodes'] = graphMemory
      ? graph.nodes
      : graph.nodes.filter((n) => n.kind !== 'memory')
    let edges: WikiGraph['edges'] = graphMemory
      ? graph.edges
      : graph.edges.filter((e) => {
          const src = graph.nodes.find((n) => n.id === e.source)
          const dst = graph.nodes.find((n) => n.id === e.target)
          return src?.kind !== 'memory' && dst?.kind !== 'memory'
        })

    let ids = new Set(nodes.map((n) => n.id))
    edges = edges.filter((e) => ids.has(e.source) && ids.has(e.target))

    if (graphScope === 'seed' && effectiveSeed && ids.has(effectiveSeed)) {
      const adj = new Map<string, Set<string>>()
      for (const e of edges) {
        if (!adj.has(e.source)) adj.set(e.source, new Set())
        if (!adj.has(e.target)) adj.set(e.target, new Set())
        adj.get(e.source)!.add(e.target)
        adj.get(e.target)!.add(e.source)
      }
      const seedId: string = effectiveSeed
      const keep = new Set<string>([seedId])
      let frontier: string[] = [seedId]
      for (let d = 0; d < 1; d++) {
        const next: string[] = []
        for (const id of frontier) {
          for (const nb of adj.get(id) ?? []) {
            if (!keep.has(nb)) {
              keep.add(nb)
              next.push(nb)
            }
          }
        }
        frontier = next
      }
      nodes = nodes.filter((n) => keep.has(n.id))
      ids = new Set(nodes.map((n) => n.id))
      edges = edges.filter((e) => ids.has(e.source) && ids.has(e.target))
    }

    const MAX_NODES = 400
    let hidden = 0
    if (nodes.length > MAX_NODES) {
      const keep = new Set(
        [...nodes]
          .sort((a, b) => (b.size ?? 0) - (a.size ?? 0))
          .slice(0, MAX_NODES)
          .map((n) => n.id)
      )
      if (effectiveSeed) keep.add(effectiveSeed)
      hidden = nodes.length - keep.size
      nodes = nodes.filter((n) => keep.has(n.id))
      edges = edges.filter((e) => keep.has(e.source) && keep.has(e.target))
    }

    return { nodes, edges, hidden }
  }, [graph, graphMemory, graphScope, effectiveSeed])

  const compilePercent =
    compileStatus && compileStatus.total > 0
      ? Math.min(100, Math.round((compileStatus.completed / compileStatus.total) * 100))
      : null
  const compileErrors = compileStatus?.errors ?? []

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      {/* 漏斗：来源 → 候选 → 概念（每个数字都能点开对应列表） */}
      <div className="grid grid-cols-4 gap-4">
        <StatCard
          label="来源·文章"
          value={sources?.articles.length ?? 0}
          testid="wiki-stat-sources"
          hint={
            sources
              ? `已编译 ${sources.article_counts.compiled} · 待编译 ${
                  sources.article_counts.stale + sources.article_counts.new
                }`
              : '编译产候选'
          }
          onClick={() => setTab('sources')}
        />
        <StatCard
          label="待审候选"
          value={stats?.pending_candidates ?? 0}
          testid="wiki-stat-candidates"
          hint="审核后才是概念"
          onClick={() => setTab('candidates')}
        />
        <StatCard
          label="已收录概念"
          value={stats?.db_pages ?? 0}
          testid="wiki-stat-concepts"
          hint="DB 里 approved + chat"
          onClick={() => {
            setSearch('')
            setTab('approved')
          }}
        />
        <StatCard
          label="磁盘概念文件"
          value={stats?.local_concepts ?? 0}
          testid="wiki-stat-local"
          hint="concepts/*.md · 点开对账"
          onClick={openReconcile}
        />
      </div>

      {/* 编译进度 / 失败提示：进行中每秒轮询 /api/wiki/status */}
      {(compileStatus?.running ||
        compileErrors.length > 0 ||
        compileErrorMsg ||
        compileNotice) &&
        !compileBannerClosed && (
        <div
          data-testid="wiki-compile-banner"
          className={cn(
            'rounded-md border px-3 py-2 text-xs',
            compileErrorMsg || compileErrors.length > 0
              ? 'border-destructive/40 bg-destructive/5 text-destructive'
              : 'border-sky-500/40 bg-sky-500/5 text-sky-700'
          )}
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="font-medium">
              {compileErrorMsg
                ? '编译启动失败'
                : compileStatus?.running
                  ? '编译中…'
                  : compileErrors.length > 0
                    ? '编译完成（部分失败）'
                    : '编译完成'}
            </span>
            {compileErrorMsg ? (
              <span data-testid="wiki-compile-error">{compileErrorMsg}</span>
            ) : (
              <>
                {compileStatus?.running && compileStatus.progress && (
                  <span data-testid="wiki-compile-progress" className="text-muted-foreground">
                    {compileStatus.progress}
                  </span>
                )}
                {!compileStatus?.running && compileNotice && compileNotice !== '编译完成' && (
                  <span data-testid="wiki-compile-progress" className="text-muted-foreground">
                    {compileNotice}
                  </span>
                )}
                {compilePercent !== null && (
                  <span className="text-muted-foreground">
                    {compileStatus?.completed ?? 0}/{compileStatus?.total ?? 0}
                  </span>
                )}
              </>
            )}
          </div>
          {compilePercent !== null && compileStatus?.running && (
            <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
              <div
                className="h-full rounded-full bg-sky-600 transition-all"
                style={{ width: `${compilePercent}%` }}
              />
            </div>
          )}
          {compileErrors.length > 0 && (
            <ul data-testid="wiki-compile-errors" className="mt-1 max-h-20 list-inside list-disc overflow-auto">
              {compileErrors.map((err, i) => (
                <li key={i} className="truncate">
                  {err}
                </li>
              ))}
            </ul>
          )}
          {!compileStatus?.running && (
            <div className="mt-1 flex justify-end">
              <button
                type="button"
                data-testid="wiki-compile-dismiss"
                className="text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                onClick={() => {
                  setCompileBannerClosed(true)
                  setCompileNotice(null)
                  setCompileErrorMsg(null)
                }}
              >
                关闭
              </button>
            </div>
          )}
        </div>
      )}

      {/* 一级选项卡提升到页面级：概念 / 来源 / 问答 / 星链（候选有货才出现） */}
      <Tabs
        value={tab}
        onValueChange={(v) => setTab(v as WikiTab)}
        className="flex min-h-0 flex-1 flex-col gap-3"
      >
        <div className="flex flex-wrap items-center gap-2">
          <TabsList>
            <TabsTrigger value="approved" data-testid="wiki-tab-approved">
              概念
              <span className="ml-1 text-[11px] opacity-60">{pages.length}</span>
            </TabsTrigger>
            <TabsTrigger value="candidates" data-testid="wiki-tab-candidates">
              候选
              <span className="ml-1 text-[11px] opacity-60">
                {stats?.pending_candidates ?? candidates.length}
              </span>
            </TabsTrigger>
            <TabsTrigger value="qa" data-testid="wiki-tab-qa">
              问答
            </TabsTrigger>
            <TabsTrigger value="sources" data-testid="wiki-tab-sources">
              来源
              {sources && (
                <span className="ml-1 text-[11px] opacity-60">{sources.articles.length}</span>
              )}
            </TabsTrigger>
            <TabsTrigger value="graph" data-testid="wiki-tab-graph">
              星链
            </TabsTrigger>
          </TabsList>
          <div className="ml-auto flex items-center gap-1.5">
            <Button
              size="sm"
              variant="outline"
              className="h-7 px-2 text-xs"
              data-testid="wiki-open-index"
              onClick={openIndex}
            >
              索引目录
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="h-7 px-2 text-xs"
              data-testid="wiki-open-embeddings"
              onClick={openEmbeddings}
            >
              向量索引
            </Button>
          </div>
        </div>

        <div className="flex min-h-0 flex-1 gap-4">
          {tab === 'approved' && (
            <SidePanel
              title="概念"
              count={pages.length}
              width="w-72"
              bodyTestId="wiki-list"
              search={{
                value: search,
                onChange: setSearch,
                placeholder: '搜索概念…',
                testId: 'wiki-search',
              }}
            >
              {pagesError ? (
                <p className="px-2 py-2 text-sm text-destructive">{pagesError}</p>
              ) : filteredPages.length === 0 ? (
                <p className="px-2 py-2 text-sm text-muted-foreground">暂无概念</p>
              ) : (
                filteredPages.map((p) => (
                  <ListRow
                    key={p.slug}
                    testId={`wiki-item-${p.slug}`}
                    selected={selectedSlug === p.slug}
                    onClick={() => {
                      // 左侧永远是「概念导航器」：点它 = 看这个概念，所以顺势切回「已收录」
                      setTab('approved')
                      setSearchParams({ slug: p.slug })
                    }}
                  >
                    <span className="min-w-0 flex-1 truncate text-left">{p.title}</span>
                    {p.source === 'common' && (
                      <Badge
                        variant="outline"
                        className="shrink-0 rounded-full px-1.5 py-0 text-[9px] text-muted-foreground"
                        title="公共库概念（只读）"
                      >
                        公共
                      </Badge>
                    )}
                    <span className="shrink-0 text-xs opacity-70">{fmtDate(p.updated_at)}</span>
                  </ListRow>
                ))
              )}
            </SidePanel>
          )}

          {tab === 'sources' && (
            <SidePanel
              title="来源"
              count={sources?.articles.length ?? 0}
              width="w-80"
              search={{
                value: sourceSearch,
                onChange: setSourceSearch,
                placeholder: '搜索来源…',
                testId: 'wiki-source-search',
              }}
              filters={
                <>
                  {SOURCE_KIND_OPTIONS.map(([v, label]) => (
                    <Button
                      key={v}
                      size="sm"
                      variant={sourceKind === v ? 'secondary' : 'ghost'}
                      className="h-6 px-1.5 text-[11px]"
                      data-testid={`wiki-source-filter-${v}`}
                      onClick={() => setSourceKind(v)}
                    >
                      {label}
                    </Button>
                  ))}
                  <Button
                    size="sm"
                    variant="outline"
                    className="ml-auto h-6 px-2 text-[11px]"
                    data-testid="wiki-compile-run"
                    disabled={compiling}
                    onClick={() => {
                      setCompileErrorMsg(null)
                      setCompileOpen(true)
                    }}
                  >
                    {compiling ? '编译中…' : '编译变更'}
                  </Button>
                </>
              }
              notice={
                // 记忆不在这里列：它属于记忆域，晋升后才会以 `_promoted/*.md` 出现在上面
                <button
                  type="button"
                  data-testid="wiki-source-goto-memory"
                  onClick={() => navigate('/app/memory')}
                  className="flex items-center gap-1 border-b border-border bg-muted/40 px-2.5 py-1.5 text-left text-[11px] text-muted-foreground hover:bg-accent"
                >
                  <span className="flex-1">
                    记忆在 Memory 页管理 · 晋升后自动出现在这里
                    {sources ? `（${sources.memory_count} 条可晋升）` : ''}
                  </span>
                  <span aria-hidden>→</span>
                </button>
              }
              bodyTestId="wiki-source-list"
              bodyClassName="p-0"
              scrollBody={false}
            >
              {sourcesError ? (
                <p className="flex items-center gap-2 p-3 text-xs text-destructive">
                  {sourcesError}
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-6 px-2 text-[11px]"
                    onClick={reloadSources}
                  >
                    重试
                  </Button>
                </p>
              ) : sourcesLoading && !sources ? (
                <p className="p-3 text-xs text-muted-foreground">加载中…</p>
              ) : filteredSources.length === 0 ? (
                <p className="p-3 text-xs text-muted-foreground">暂无来源</p>
              ) : (
                filteredSources.map((s) => (
                  <button
                    key={s.key}
                    type="button"
                    data-testid={`wiki-source-item-${s.key}`}
                    onClick={() => setSourceSel(s)}
                    className={cn(
                      'flex w-full items-center gap-2 border-b border-border/50 px-2.5 py-1.5 text-left hover:bg-accent',
                      sourceSel?.key === s.key && 'bg-primary/10'
                    )}
                  >
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-xs">{s.title}</span>
                      <span className="block truncate text-[10px] text-muted-foreground">
                        {s.subtitle}
                      </span>
                    </span>
                    {/* 编译状态：待编译 / 已编译用颜色区分 */}
                    <Badge
                      variant="outline"
                      data-testid={`wiki-source-state-${s.key}`}
                      className={cn(
                        'shrink-0 rounded-full px-1.5 py-0 text-[10px]',
                        sourceStateMeta(s.state).className
                      )}
                    >
                      {sourceStateMeta(s.state).label}
                    </Badge>
                    {/* 气泡：文章的出身（普通文章 / 记忆晋升而来） */}
                    <Badge
                      variant="outline"
                      data-testid={`wiki-source-badge-${s.key}`}
                      className={cn(
                        'shrink-0 rounded-full px-1.5 py-0 text-[10px]',
                        s.type === 'article'
                          ? 'border-sky-500/60 bg-sky-500/10 text-sky-700'
                          : 'border-amber-500/60 bg-amber-500/10 text-amber-700'
                      )}
                    >
                      {s.type === 'article' ? '文章' : '来自记忆'}
                    </Badge>
                  </button>
                ))
              )}
            </SidePanel>
          )}

          {tab === 'qa' && (
            <SidePanel
              title="历史提问"
              count={qaHistory.length}
              width="w-64"
              bodyTestId="wiki-qa-history"
              bodyClassName="p-0"
              scrollBody={false}
            >
              {qaHistoryError ? (
                <p className="px-2.5 py-2 text-xs text-destructive">{qaHistoryError}</p>
              ) : qaHistoryLoading && qaHistory.length === 0 ? (
                <p className="px-2.5 py-2 text-xs text-muted-foreground">加载中…</p>
              ) : qaHistory.length === 0 ? (
                <p className="px-2.5 py-2 text-xs text-muted-foreground">
                  勾选“保存为查询页”的提问会出现在这里
                </p>
              ) : (
                qaHistory.map((q) => (
                  <button
                    key={q.slug}
                    type="button"
                    data-testid={`wiki-qa-history-${q.slug}`}
                    onClick={() => void openSavedQuery(q)}
                    className={cn(
                      'flex w-full items-center gap-2 border-b border-border/50 px-2.5 py-1.5 text-left hover:bg-accent',
                      qaSavedView?.slug === q.slug && 'bg-primary/10'
                    )}
                  >
                    <span className="min-w-0 flex-1 truncate text-xs">{q.title}</span>
                  </button>
                ))
              )}
            </SidePanel>
          )}

        <main className="flex min-h-0 flex-1 flex-col">
            <TabsContent
              value="approved"
              className="min-h-0 flex-1 overflow-hidden"
            >
              {selectedSlug ? (
                detailLoading ? (
                  <p className="p-6 text-sm text-muted-foreground">加载中…</p>
                ) : detailError ? (
                  <p className="p-6 text-sm text-destructive">{detailError}</p>
                ) : detail ? (
                  <Card className="flex h-full flex-col overflow-hidden">
                    <div className="flex flex-wrap items-center gap-2 border-b border-border px-6 py-3">
                      <h1
                        data-testid="wiki-detail-title"
                        className="text-xl font-semibold"
                      >
                        {detail.title}
                      </h1>
                      <Badge variant="secondary">{detail.kind}</Badge>
                      {detail.source === 'common' && (
                        <Badge
                          variant="outline"
                          data-testid="wiki-detail-readonly"
                          className="rounded-full border-violet-500/50 bg-violet-500/10 px-2 py-0 text-[10px] text-violet-700"
                        >
                          公共库 · 只读
                        </Badge>
                      )}
                      {detail.updated_at && (
                        <span className="text-[11px] text-muted-foreground">
                          更新于 {fmtDate(detail.updated_at)}
                        </span>
                      )}
                      <div className="ml-auto flex items-center gap-2">
                        {detail.source === 'common' ? (
                          <span className="text-[11px] text-muted-foreground">
                            公共库概念不可编辑或删除
                          </span>
                        ) : (
                          <>
                            <Button
                              size="sm"
                              variant="outline"
                              className="h-7 px-2 text-xs"
                              data-testid="wiki-edit-open"
                              onClick={openEdit}
                            >
                              编辑
                            </Button>
                            <Button
                              size="sm"
                              variant="destructive"
                              className="h-7 px-2 text-xs"
                              data-testid="wiki-delete-open"
                              onClick={() => {
                                setDeleteError(null)
                                setDeleteOpen(true)
                              }}
                            >
                              删除
                            </Button>
                          </>
                        )}
                      </div>
                    </div>
                    <ScrollArea className="flex-1">
                      <div className="p-6">
                        <ServerMarkdown
                          testId="wiki-prose"
                          text={detail.body.replace(/^#\s+[^\n]*\n?/, '')}
                        />

                        {detail.sources.length > 0 && (
                          <div className="mt-6">
                            <h2 className="mb-2 text-sm font-medium">溯源</h2>
                            <div
                              data-testid="wiki-sources"
                              className="flex flex-wrap gap-2"
                            >
                              {detail.sources.map((s) => (
                                <Badge key={s} variant="outline">
                                  {s}
                                </Badge>
                              ))}
                            </div>
                          </div>
                        )}

                        {detail.links.length > 0 && (
                          <div className="mt-6">
                            <h2 className="mb-2 text-sm font-medium">星链邻居</h2>
                            <div
                              data-testid="wiki-links"
                              className="flex flex-wrap gap-2"
                            >
                              {detail.links.map((link) => (
                                <Button
                                  key={link}
                                  variant="outline"
                                  size="sm"
                                  data-testid={`wiki-link-${link}`}
                                  className="h-auto"
                                  onClick={() => setSearchParams({ slug: link })}
                                >
                                  {slugToTitle[link] ?? link}
                                </Button>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    </ScrollArea>
                  </Card>
                ) : null
              ) : (
                <div className="flex h-full items-center justify-center p-6 text-sm text-muted-foreground">
                  请在左侧选择一篇概念
                </div>
              )}
            </TabsContent>

            <TabsContent
              value="candidates"
              className="min-h-0 flex-1 overflow-hidden"
            >
              {candidatesLoading ? (
                <p className="p-6 text-sm text-muted-foreground">加载中…</p>
              ) : candidatesError ? (
                <p className="p-6 text-sm text-destructive">{candidatesError}</p>
              ) : candidates.length === 0 ? (
                <div
                  data-testid="wiki-candidates-empty"
                  className="flex h-full items-center justify-center p-6 text-sm text-muted-foreground"
                >
                  暂无候选
                </div>
              ) : (
                <div
                  data-testid="wiki-candidates"
                  className="flex h-full min-h-0 flex-col gap-3 overflow-y-auto pr-1"
                >
                  {candidates.map((c) => (
                    <Card
                      key={c.id}
                      data-testid={`wiki-candidate-${c.slug}`}
                      className="shrink-0 p-4"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <p className="truncate text-sm font-medium">{c.title}</p>
                            <Badge
                              variant="outline"
                              className={cn(
                                'shrink-0 text-[10px]',
                                (c as WikiPageItem & { origin?: string }).origin === 'memory'
                                  ? 'border-amber-500/50 text-amber-700'
                                  : 'border-sky-500/50 text-sky-700'
                              )}
                              data-testid={`wiki-candidate-origin-${c.slug}`}
                            >
                              {(c as WikiPageItem & { origin?: string }).origin === 'memory'
                                ? '来自记忆'
                                : '来自文章'}
                            </Badge>
                          </div>
                          <p className="mt-1 truncate text-xs text-muted-foreground">
                            {c.summary}
                          </p>
                          {c.sources.length > 0 && (
                            <p className="mt-1 truncate text-[10px] text-muted-foreground/70">
                              来源：{c.sources.slice(0, 3).join(' · ')}
                            </p>
                          )}
                        </div>
                        <div className="flex shrink-0 gap-2">
                          <Button
                            size="sm"
                            data-testid={`wiki-approve-${c.slug}`}
                            onClick={() => handleApprove(c.id)}
                          >
                            通过
                          </Button>
                          <Button
                            size="sm"
                            variant="destructive"
                            data-testid={`wiki-reject-${c.slug}`}
                            onClick={() => handleReject(c.id)}
                          >
                            拒绝
                          </Button>
                        </div>
                      </div>
                    </Card>
                  ))}
                </div>
              )}
            </TabsContent>

            {/* 知识问答：基于概念库回答并列出引用；可保存为查询页 */}
            <TabsContent value="qa" className="min-h-0 flex-1 overflow-hidden">
              <Card className="flex h-full flex-col overflow-hidden">
                <form
                  onSubmit={handleAsk}
                  data-testid="wiki-qa-form"
                  className="flex flex-wrap items-end gap-2 border-b border-border p-4"
                >
                  <Textarea
                    data-testid="wiki-qa-input"
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                    placeholder="向知识库提问，例如：某个概念是什么？"
                    rows={2}
                    className="min-h-16 flex-1 resize-none"
                  />
                  <div className="flex items-center gap-2">
                    <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <input
                        type="checkbox"
                        data-testid="wiki-qa-save"
                        checked={qaSave}
                        onChange={(e) => setQaSave(e.target.checked)}
                      />
                      保存为查询页
                    </label>
                    <Button
                      type="submit"
                      size="sm"
                      data-testid="wiki-qa-submit"
                      disabled={qaLoading || !question.trim()}
                    >
                      {qaLoading ? '回答中…' : '提问'}
                    </Button>
                  </div>
                </form>
                <ScrollArea className="min-h-0 flex-1">
                  <div className="p-5">
                    {qaError && (
                      <p data-testid="wiki-qa-error" className="mb-3 text-sm text-destructive">
                        {qaError}
                      </p>
                    )}
                    {qaSavedLoading ? (
                      <p className="text-sm text-muted-foreground">加载中…</p>
                    ) : qaSavedView ? (
                      <div data-testid="wiki-qa-saved">
                        <ServerMarkdown testId="wiki-qa-answer" text={qaSavedView.content} />
                      </div>
                    ) : qaResult ? (
                      <div data-testid="wiki-qa-result">
                        <ServerMarkdown testId="wiki-qa-answer" text={qaResult.answer} />
                        {(qaResult.sources ?? []).length > 0 && (
                          <div className="mt-4">
                            <h2 className="mb-2 text-sm font-medium">引用概念</h2>
                            <div
                              data-testid="wiki-qa-sources"
                              className="flex flex-wrap gap-2"
                            >
                              {qaResult.sources.map((s) => (
                                <Badge key={s} variant="outline">
                                  {s}
                                </Badge>
                              ))}
                            </div>
                          </div>
                        )}
                      </div>
                    ) : (
                      <p data-testid="wiki-qa-empty" className="text-sm text-muted-foreground">
                        输入问题，基于已收录概念回答并列出引用；可勾选保存为查询页。
                      </p>
                    )}
                  </div>
                </ScrollArea>
              </Card>
            </TabsContent>

            {/* 来源：文章（编译→候选）+ 记忆（晋升→落成文章→编译→候选） */}
            <TabsContent
              value="sources"
              className="min-h-0 flex-1 overflow-hidden"
            >
              {!sourceSel ? (
                <div className="flex h-full items-center justify-center rounded-md border border-dashed border-border text-sm text-muted-foreground">
                  左侧选一个来源（文章或记忆）
                </div>
              ) : (
                <Card
                  data-testid="wiki-source-detail"
                  className="flex h-full flex-col overflow-hidden"
                >
                  <div className="flex flex-wrap items-center gap-2 border-b border-border px-5 py-3">
                    <h1 className="min-w-0 truncate text-xl font-semibold">{sourceSel.title}</h1>
                    <Badge
                      variant="outline"
                      className={cn(
                        'rounded-full px-2 py-0 text-[10px]',
                        sourceSel.type === 'article'
                          ? 'border-sky-500/60 bg-sky-500/10 text-sky-700'
                          : 'border-amber-500/60 bg-amber-500/10 text-amber-700'
                      )}
                      data-testid="wiki-source-detail-badge"
                    >
                      {sourceSel.type === 'article' ? '文章' : '来自记忆'}
                    </Badge>
                    {sourceSel.state && (
                      <Badge
                        variant="outline"
                        data-testid="wiki-source-detail-state"
                        className={cn(
                          'rounded-full px-2 py-0 text-[10px]',
                          sourceStateMeta(sourceSel.state).className
                        )}
                      >
                        {sourceStateMeta(sourceSel.state).label}
                      </Badge>
                    )}
                    <span className="min-w-0 truncate text-[11px] text-muted-foreground">
                      {sourceSel.subtitle}
                    </span>
                  </div>
                  <div className="min-h-0 flex-1 overflow-y-auto">
                    <div className="p-5">
                      {sourceDetailLoading ? (
                        <p className="text-sm text-muted-foreground">加载中…</p>
                      ) : (
                        <ServerMarkdown text={sourceDetail?.text ?? ''} />
                      )}
                    </div>
                  </div>
                </Card>
              )}
            </TabsContent>

            <TabsContent value="graph" className="min-h-0 flex-1 overflow-hidden">
              <div className="flex h-full flex-col gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="flex items-center gap-0.5 rounded-md border border-border p-0.5">
                    <Button
                      size="sm"
                      variant={graphScope === 'seed' ? 'secondary' : 'ghost'}
                      className="h-7 px-2 text-xs"
                      data-testid="wiki-graph-scope-seed"
                      onClick={() => {
                        if (!effectiveSeed) {
                          const top = [...(graph?.nodes ?? [])]
                            .filter((n) => graphMemory || n.kind !== 'memory')
                            .sort((a, b) => (b.size ?? 0) - (a.size ?? 0))[0]
                          if (top) setGraphSeed(top.id)
                        }
                        setGraphScope('seed')
                      }}
                    >
                      只看直接邻居
                    </Button>
                    <Button
                      size="sm"
                      variant={graphScope === 'all' ? 'secondary' : 'ghost'}
                      className="h-7 px-2 text-xs"
                      data-testid="wiki-graph-scope-all"
                      onClick={() => setGraphScope('all')}
                    >
                      全图
                    </Button>
                  </div>

                  <Button
                    size="sm"
                    variant={graphMemory ? 'secondary' : 'ghost'}
                    className="h-7 px-2 text-xs"
                    data-testid="wiki-graph-memory"
                    aria-pressed={graphMemory}
                    onClick={() => setGraphMemory((v) => !v)}
                  >
                    含记忆
                  </Button>

                  <span data-testid="wiki-graph-count" className="text-xs text-muted-foreground">
                    {graphView.nodes.length} 节点 · {graphView.edges.length} 边
                    {graphView.hidden > 0 ? `（超出上限折叠 ${graphView.hidden}）` : ''}
                  </span>
                  {effectiveSeed && (
                    <span
                      data-testid="wiki-graph-seed"
                      className="max-w-[220px] truncate text-[11px] text-muted-foreground"
                      title={effectiveSeed}
                    >
                      中心：{effectiveSeed}
                    </span>
                  )}

                  <div className="ml-auto flex items-center gap-3 text-[11px] text-muted-foreground">
                    <span className="flex items-center gap-1">
                      <i className="size-2 rounded-full" style={{ background: 'var(--primary)' }} />
                      概念
                    </span>
                    <span className="flex items-center gap-1">
                      <i className="size-2 rounded-full" style={{ background: '#7c3aed' }} />
                      公共库
                    </span>
                    <span className="flex items-center gap-1">
                      <i className="size-2 rounded-full" style={{ background: '#d97706' }} />
                      记忆
                    </span>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 px-2 text-xs"
                      data-testid="wiki-graph-reset"
                      onClick={() => setGraphEpoch((n) => n + 1)}
                    >
                      重置视图
                    </Button>
                  </div>
                </div>

                <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-md border border-border bg-background">
                    {graphLoading ? (
                      <p className="p-6 text-sm text-muted-foreground">加载中…</p>
                    ) : graphView.nodes.length === 0 ? (
                      <p className="p-6 text-sm text-muted-foreground">还没有可展示的星链</p>
                    ) : (
                      <StarGraph
                        key={`${graphEpoch}-${graphScope}-${graphMemory}`}
                        nodes={graphView.nodes}
                        edges={graphView.edges}
                        seed={effectiveSeed}

                        onSelect={handleGraphSelect}
                      />
                    )}
                </div>
                <p className="text-[11px] text-muted-foreground">
                  点节点打开概念；滚轮缩放、拖拽平移；悬停高亮邻居。节点大小 = 出链数。
                </p>
              </div>
            </TabsContent>
          </main>
        </div>
      </Tabs>

      <Dialog open={reconcileOpen} onOpenChange={setReconcileOpen}>
        <DialogContent data-testid="wiki-reconcile-dialog" className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>库内 vs 磁盘 · 对账</DialogTitle>
          </DialogHeader>
          {reconcile ? (
            <div className="space-y-3 text-sm">
              <p className="text-muted-foreground">
                库内 {reconcile.db_count} · 磁盘 {reconcile.file_count} · 仅库{' '}
                {reconcile.db_only.length} · 仅文件 {reconcile.file_only.length}
              </p>
              <div data-testid="wiki-reconcile-db-only">
                <h4 className="text-xs font-medium text-muted-foreground">
                  仅库（DB 有记录，盘上没有 md）
                </h4>
                {reconcile.db_only.length === 0 ? (
                  <p className="mt-1 text-xs text-muted-foreground">无</p>
                ) : (
                  <ul className="mt-1 max-h-32 overflow-auto text-xs">
                    {reconcile.db_only.map((n) => (
                      <li key={n.slug} className="truncate">
                        {n.title}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div data-testid="wiki-reconcile-file-only">
                <h4 className="text-xs font-medium text-muted-foreground">
                  仅文件（盘上有 md，DB 里没有）
                </h4>
                {reconcile.file_only.length === 0 ? (
                  <p className="mt-1 text-xs text-muted-foreground">无</p>
                ) : (
                  <ul className="mt-1 max-h-32 overflow-auto text-xs">
                    {reconcile.file_only.map((n) => (
                      <li key={n.slug} className="truncate">
                        {n.title}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          ) : reconcileFailed ? (
            <p className="text-sm text-destructive">
              对账失败：后端可能还没更新到这个版本（需要重启 PLW 服务）。
            </p>
          ) : (
            <p className="text-sm text-muted-foreground">加载中…</p>
          )}
        </DialogContent>
      </Dialog>

      <Dialog open={editOpen} onOpenChange={setEditOpen}>
        <DialogContent data-testid="wiki-edit-dialog" className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>编辑概念</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <div>
              <label className="mb-1 block text-xs text-muted-foreground">标题</label>
              <Input
                data-testid="wiki-edit-title"
                value={editTitle}
                maxLength={200}
                onChange={(e) => setEditTitle(e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-muted-foreground">摘要</label>
              <Textarea
                data-testid="wiki-edit-summary"
                value={editSummary}
                rows={2}
                onChange={(e) => setEditSummary(e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-muted-foreground">正文（Markdown）</label>
              <Textarea
                data-testid="wiki-edit-body"
                value={editBody}
                rows={14}
                className="font-mono text-xs"
                onChange={(e) => setEditBody(e.target.value)}
              />
            </div>
            {editError && (
              <p data-testid="wiki-edit-error" className="text-sm text-destructive">
                {editError}
              </p>
            )}
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setEditOpen(false)} disabled={editSaving}>
              取消
            </Button>
            <Button
              data-testid="wiki-edit-save"
              onClick={() => void handleSaveEdit()}
              disabled={editSaving}
            >
              {editSaving ? '保存中…' : '保存'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <DialogContent data-testid="wiki-delete-dialog">
          <DialogHeader>
            <DialogTitle>删除概念</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            确认删除概念「{detail?.title}」？会同时删除库内记录与 concepts/ 磁盘文件，且不可恢复。
          </p>
          {deleteError && (
            <p data-testid="wiki-delete-error" className="text-sm text-destructive">
              {deleteError}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setDeleteOpen(false)} disabled={deleting}>
              取消
            </Button>
            <Button
              variant="destructive"
              data-testid="wiki-delete-confirm"
              onClick={() => void handleDelete()}
              disabled={deleting}
            >
              {deleting ? '删除中…' : '确认删除'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={indexOpen} onOpenChange={setIndexOpen}>
        <DialogContent data-testid="wiki-index-dialog" className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>知识库索引（index.md）</DialogTitle>
          </DialogHeader>
          {indexLoading ? (
            <p className="text-sm text-muted-foreground">加载中…</p>
          ) : indexError ? (
            <p data-testid="wiki-index-error" className="text-sm text-destructive">
              {indexError}
            </p>
          ) : indexContent.trim() ? (
            <ScrollArea className="max-h-[60vh]">
              <div data-testid="wiki-index-content" className="pr-3">
                <ServerMarkdown text={indexContent} />
              </div>
            </ScrollArea>
          ) : (
            <p data-testid="wiki-index-empty" className="text-sm text-muted-foreground">
              索引为空，编译或编辑概念后会自动生成。
            </p>
          )}
          <div className="flex justify-end">
            <Button variant="outline" size="sm" onClick={loadIndexContent} disabled={indexLoading}>
              刷新
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={embOpen} onOpenChange={setEmbOpen}>
        <DialogContent data-testid="wiki-embeddings-dialog" className="max-w-lg">
          <DialogHeader>
            <DialogTitle>向量索引</DialogTitle>
          </DialogHeader>
          {embLoading && !embStatus ? (
            <p className="text-sm text-muted-foreground">加载中…</p>
          ) : embError ? (
            <p data-testid="wiki-embeddings-error" className="text-sm text-destructive">
              {embError}
            </p>
          ) : embStatus ? (
            <div className="space-y-2 text-sm" data-testid="wiki-embeddings-status">
              <div className="flex flex-wrap gap-1.5">
                <Badge variant={embStatus.configured ? 'secondary' : 'outline'}>
                  {embStatus.configured ? '已配置' : '未配置'}
                </Badge>
                <Badge variant="outline">{embStatus.engine}</Badge>
                {embStatus.model && <Badge variant="outline">{embStatus.model}</Badge>}
              </div>
              <p className="text-muted-foreground">
                已索引 {embStatus.indexed_count} 个概念 · 索引文件{' '}
                {embStatus.index_exists ? '已生成' : '不存在'}
              </p>
            </div>
          ) : null}
          {embMessage && (
            <p data-testid="wiki-embeddings-message" className="text-xs text-emerald-600">
              {embMessage}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => void loadEmbStatus()}
              disabled={embLoading}
            >
              刷新状态
            </Button>
            <Button
              size="sm"
              data-testid="wiki-embeddings-build"
              onClick={() => void handleBuildEmbeddings()}
              disabled={embBuilding}
            >
              {embBuilding ? '提交中…' : '重建向量索引'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={compileOpen} onOpenChange={setCompileOpen}>
        <DialogContent data-testid="wiki-compile-dialog">
          <DialogHeader>
            <DialogTitle>编译知识库</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            编译会调用 LLM 把<b>改过的文章</b>重新抽取成概念候选，将消耗 LLM 配额；
            产出是<b>候选</b>，还得你审核通过才会进「概念」。
          </p>
          {sources && (
            <p className="text-xs text-muted-foreground">
              本次待编译：改了没编 {sources.article_counts.stale} 篇 · 从未编译{' '}
              {sources.article_counts.new} 篇
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setCompileOpen(false)}>
              取消
            </Button>
            <Button
              data-testid="wiki-compile-confirm"
              disabled={compiling}
              onClick={handleCompile}
            >
              {compiling ? '编译中…' : '开始编译'}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}

