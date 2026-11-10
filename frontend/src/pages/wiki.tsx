import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Network, Sparkles } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  approveWikiCandidate,
  fetchMemoryList,
  fetchWikiCandidates,
  fetchWikiGraph,
  fetchWikiPage,
  fetchWikiPages,
  fetchWikiStats,
  rejectWikiCandidate,
  type MemoryItem,
  type WikiGraph,
  type WikiPageItem,
  type WikiStats,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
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
}: {
  label: string
  value: number
  testid: string
}) {
  return (
    <Card className="p-4">
      <p className="text-sm text-muted-foreground">{label}</p>
      <p data-testid={testid} className="mt-1 text-2xl font-semibold">
        {value}
      </p>
    </Card>
  )
}

function GraphSvg({
  graph,
  onSelect,
}: {
  graph: WikiGraph
  onSelect: (slug: string) => void
}) {
  const nodes = graph.nodes
  const n = nodes.length
  const cx = 300
  const cy = 200
  const radius = 150
  const pos = new Map<string, { x: number; y: number }>()

  nodes.forEach((node, i) => {
    const angle = (2 * Math.PI * i) / Math.max(n, 1) - Math.PI / 2
    pos.set(node.id, {
      x: cx + radius * Math.cos(angle),
      y: cy + radius * Math.sin(angle),
    })
  })

  return (
    <svg
      data-testid="wiki-graph"
      viewBox="0 0 600 400"
      className="w-full"
      role="img"
      aria-label="星链图"
    >
      {graph.edges.map((edge, i) => {
        const a = pos.get(edge.source)
        const b = pos.get(edge.target)
        if (!a || !b) return null
        return (
          <line
            key={`${edge.source}-${edge.target}-${i}`}
            x1={a.x}
            y1={a.y}
            x2={b.x}
            y2={b.y}
            strokeWidth={1.5}
            style={{ stroke: 'var(--border)' }}
          />
        )
      })}
      {nodes.map((node) => {
        const p = pos.get(node.id)
        if (!p) return null
        const r = 6 + Math.min(node.size, 5) * 3
        return (
          <g
            key={node.id}
            data-testid={`graph-node-${node.id}`}
            style={{ cursor: 'pointer' }}
            onClick={() => onSelect(node.id)}
          >
            <title>{node.label}</title>
            <circle
              cx={p.x}
              cy={p.y}
              r={r}
              style={{ fill: 'var(--primary)', opacity: 0.85 }}
            />
            <text
              x={p.x}
              y={p.y + r + 14}
              textAnchor="middle"
              fontSize={12}
              style={{ fill: 'var(--muted-foreground)' }}
            >
              {node.label}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

export default function WikiPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const selectedSlug = searchParams.get('slug')

  const [tab, setTab] = useState<'approved' | 'candidates' | 'memory'>('approved')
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

  const [memories, setMemories] = useState<MemoryItem[]>([])
  const [memoriesLoading, setMemoriesLoading] = useState(false)
  const [memoriesError, setMemoriesError] = useState<string | null>(null)

  const [graph, setGraph] = useState<WikiGraph | null>(null)
  const [graphOpen, setGraphOpen] = useState(false)
  const [compileOpen, setCompileOpen] = useState(false)

  useEffect(() => {
    fetchWikiStats().then(setStats).catch(() => {})
    fetchWikiPages()
      .then(setPages)
      .catch(() => setPagesError('加载概念列表失败'))
    refreshCandidates()
  }, [])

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

  useEffect(() => {
    if (tab !== 'memory') return
    let cancelled = false
    setMemoriesLoading(true)
    setMemoriesError(null)
    fetchMemoryList()
      .then((m) => {
        if (!cancelled) setMemories(m.items)
      })
      .catch(() => {
        if (!cancelled) setMemoriesError('加载记忆失败')
      })
      .finally(() => {
        if (!cancelled) setMemoriesLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [tab])

  function refreshCandidates() {
    setCandidatesLoading(true)
    setCandidatesError(null)
    fetchWikiCandidates()
      .then((c) => setCandidates(c))
      .catch(() => setCandidatesError('加载候选失败'))
      .finally(() => setCandidatesLoading(false))
  }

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

  async function openGraph() {
    setGraphOpen(true)
    const g = await fetchWikiGraph()
    setGraph(g)
  }

  function handleGraphSelect(slug: string) {
    setGraphOpen(false)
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

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <div className="grid grid-cols-4 gap-4">
        <StatCard label="概念" value={stats?.db_pages ?? 0} testid="wiki-stat-concepts" />
        <StatCard
          label="候选"
          value={stats?.pending_candidates ?? 0}
          testid="wiki-stat-candidates"
        />
        <StatCard
          label="本地概念"
          value={stats?.local_concepts ?? 0}
          testid="wiki-stat-local"
        />
        <StatCard
          label="公共库"
          value={stats?.common_concepts ?? 0}
          testid="wiki-stat-common"
        />
      </div>

      <div className="flex min-h-0 flex-1 gap-4">
        <Card className="flex w-72 shrink-0 flex-col overflow-hidden">
          <div className="border-b border-border p-3">
            <Input
              data-testid="wiki-search"
              placeholder="搜索概念…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <ScrollArea className="flex-1">
            <div data-testid="wiki-list" className="flex flex-col gap-1 p-2">
              {pagesError ? (
                <p className="px-2 py-2 text-sm text-destructive">{pagesError}</p>
              ) : filteredPages.length === 0 ? (
                <p className="px-2 py-2 text-sm text-muted-foreground">暂无概念</p>
              ) : (
                filteredPages.map((p) => (
                  <Button
                    key={p.slug}
                    variant="ghost"
                    data-testid={`wiki-item-${p.slug}`}
                    className={cn(
                      'h-[34px] w-full justify-start rounded-md px-2 text-sm font-normal',
                      selectedSlug === p.slug
                        ? 'bg-primary text-primary-foreground hover:bg-primary hover:text-primary-foreground'
                        : 'text-foreground'
                    )}
                    onClick={() => setSearchParams({ slug: p.slug })}
                  >
                    <span className="min-w-0 flex-1 truncate text-left">{p.title}</span>
                    <span className="shrink-0 text-xs opacity-70">
                      {fmtDate(p.updated_at)}
                    </span>
                  </Button>
                ))
              )}
            </div>
          </ScrollArea>
          <div className="flex gap-2 border-t border-border p-3">
            <Button
              variant="outline"
              size="sm"
              data-testid="wiki-graph-open"
              className="flex-1"
              onClick={openGraph}
            >
              <Network className="size-4" aria-hidden />
              星链图
            </Button>
            <Button
              size="sm"
              data-testid="wiki-compile"
              className="flex-1"
              onClick={() => setCompileOpen(true)}
            >
              <Sparkles className="size-4" aria-hidden />
              编译
            </Button>
          </div>
        </Card>

        <main className="flex min-h-0 flex-1 flex-col">
          <Tabs
            value={tab}
            onValueChange={(v) => setTab(v as 'approved' | 'candidates' | 'memory')}
            className="flex min-h-0 flex-1 flex-col"
          >
            <TabsList className="self-start">
              <TabsTrigger value="approved" data-testid="wiki-tab-approved">
                已收录
              </TabsTrigger>
              <TabsTrigger value="candidates" data-testid="wiki-tab-candidates">
                候选
              </TabsTrigger>
              <TabsTrigger value="memory" data-testid="wiki-tab-memory">
                记忆
              </TabsTrigger>
            </TabsList>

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
                    <div className="flex items-center gap-2 border-b border-border px-6 py-3">
                      <h1
                        data-testid="wiki-detail-title"
                        className="text-lg font-semibold"
                      >
                        {detail.title}
                      </h1>
                      <Badge variant="secondary">{detail.kind}</Badge>
                    </div>
                    <ScrollArea className="flex-1">
                      <div className="p-6">
                        <article
                          data-testid="wiki-prose"
                          className="prose prose-neutral max-w-none"
                        >
                          <ReactMarkdown remarkPlugins={[remarkGfm]}>
                            {detail.body.replace(/^#\s+[^\n]*\n?/, '')}
                          </ReactMarkdown>
                        </article>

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
                  className="flex flex-1 flex-col gap-3 overflow-auto"
                >
                  {candidates.map((c) => (
                    <Card
                      key={c.id}
                      data-testid={`wiki-candidate-${c.slug}`}
                      className="p-4"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium">{c.title}</p>
                          <p className="mt-1 truncate text-xs text-muted-foreground">
                            {c.summary}
                          </p>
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

            <TabsContent
              value="memory"
              className="min-h-0 flex-1 overflow-hidden"
            >
              {memoriesLoading ? (
                <p className="p-6 text-sm text-muted-foreground">加载中…</p>
              ) : memoriesError ? (
                <p className="p-6 text-sm text-destructive">{memoriesError}</p>
              ) : memories.length === 0 ? (
                <div
                  data-testid="wiki-memories-empty"
                  className="flex h-full items-center justify-center p-6 text-sm text-muted-foreground"
                >
                  暂无记忆
                </div>
              ) : (
                <ScrollArea className="h-full">
                  <div data-testid="wiki-memories" className="flex flex-col gap-2">
                    {memories.map((m) => (
                      <Card
                        key={m.slug}
                        data-testid={`wiki-memory-${m.slug}`}
                        className="p-4"
                      >
                        <div className="flex items-center gap-2">
                          <Badge variant="secondary">{m.kind}</Badge>
                          <Badge variant="outline">{m.status}</Badge>
                          <span className="text-xs text-muted-foreground">
                            {m.created_at}
                          </span>
                        </div>
                        <p className="mt-2 text-sm">{m.body}</p>
                      </Card>
                    ))}
                  </div>
                </ScrollArea>
              )}
            </TabsContent>
          </Tabs>
        </main>
      </div>

      <Dialog open={graphOpen} onOpenChange={setGraphOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>星链图</DialogTitle>
          </DialogHeader>
          {graph ? (
            <GraphSvg graph={graph} onSelect={handleGraphSelect} />
          ) : (
            <p className="text-sm text-muted-foreground">加载中…</p>
          )}
        </DialogContent>
      </Dialog>

      <Dialog open={compileOpen} onOpenChange={setCompileOpen}>
        <DialogContent data-testid="wiki-compile-dialog">
          <DialogHeader>
            <DialogTitle>编译知识库</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            编译会调用 LLM 生成概念页，将消耗 LLM 配额。此功能 R2b 接入。
          </p>
          <Button onClick={() => setCompileOpen(false)}>知道了</Button>
        </DialogContent>
      </Dialog>
    </div>
  )
}
