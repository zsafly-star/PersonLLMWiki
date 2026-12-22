import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowUpRight, Brain, Plus, Trash2 } from 'lucide-react'
import {
  fetchMemoryList,
  forgetMemory,
  promoteMemory,
  rememberMemory,
  type MemoryItem,
} from '@/lib/api'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import SidePanel from '@/components/composed/SidePanel'
import { SplitMain, SplitView } from '@/components/composed/SplitView'

const KINDS: { value: string; label: string }[] = [
  { value: '', label: '全部类型' },
  { value: 'preference', label: '偏好' },
  { value: 'fact', label: '事实' },
  { value: 'decision', label: '决策' },
  { value: 'other', label: '其他' },
]

const STATUSES: { value: string; label: string }[] = [
  { value: '', label: '全部' },
  { value: 'auto', label: '待确认' },
  { value: 'promoted', label: '已晋升' },
  { value: 'revoked', label: '已撤回' },
]

const NEW_KINDS = ['fact', 'preference', 'decision', 'other']

function fmtTime(iso: string): string {
  if (!iso) return '—'
  return iso.slice(0, 16).replace('T', ' ')
}

function firstLine(body: string): string {
  const line = (body || '').split('\n').find((l) => l.trim()) ?? ''
  return line.replace(/^#+\s*/, '').trim()
}

// v1.9.0 P3c：两栏（左列表 + 右详情）。记忆是长正文，用卡片网格会浪费横向空间、也读不全。
export default function MemoryPage() {
  const navigate = useNavigate()

  const [items, setItems] = useState<MemoryItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [kind, setKind] = useState('')
  const [status, setStatus] = useState('auto')
  const [search, setSearch] = useState('')

  const [selectedSlug, setSelectedSlug] = useState<string | null>(null)

  const [newOpen, setNewOpen] = useState(false)
  const [newBody, setNewBody] = useState('')
  const [newKind, setNewKind] = useState('fact')
  const [promoteOpen, setPromoteOpen] = useState(false)
  const [forgetOpen, setForgetOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [actionMsg, setActionMsg] = useState<string | null>(null)

  const reload = useCallback(async () => {
    const m = await fetchMemoryList()
    setItems(m.items ?? [])
    return m.items ?? []
  }, [])

  useEffect(() => {
    let cancelled = false
    fetchMemoryList()
      .then((m) => {
        if (!cancelled) setItems(m.items ?? [])
      })
      .catch(() => {
        if (!cancelled) setError('加载记忆失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const shown = useMemo(() => {
    const kw = search.trim().toLowerCase()
    return items.filter((m) => {
      if (kind && m.kind !== kind) return false
      if (status && m.status !== status) return false
      if (!kw) return true
      return m.slug.toLowerCase().includes(kw) || (m.body || '').toLowerCase().includes(kw)
    })
  }, [items, kind, status, search])

  const current = useMemo(() => {
    if (shown.length === 0) return null
    return shown.find((m) => m.slug === selectedSlug) ?? shown[0]
  }, [shown, selectedSlug])

  const counts = useMemo(() => {
    const c = { auto: 0, promoted: 0, revoked: 0 }
    for (const m of items) {
      if (m.status === 'auto') c.auto++
      else if (m.status === 'promoted') c.promoted++
      else if (m.status === 'revoked') c.revoked++
    }
    return c
  }, [items])

  // 分面计数：类型的计数按当前状态算，状态的计数按当前类型算
  const kindCounts = useMemo(() => {
    const base = status ? items.filter((m) => m.status === status) : items
    const c: Record<string, number> = {}
    for (const m of base) c[m.kind] = (c[m.kind] ?? 0) + 1
    return c
  }, [items, status])

  const statusCounts = useMemo(() => {
    const base = kind ? items.filter((m) => m.kind === kind) : items
    const c: Record<string, number> = { '': base.length }
    for (const m of base) c[m.status] = (c[m.status] ?? 0) + 1
    return c
  }, [items, kind])

  // 同源记忆：来源相同（同一次会话 / 同一个项目）的其他条目
  const sameSource = useMemo(() => {
    if (!current?.source) return []
    return items
      .filter((m) => m.source === current.source && m.slug !== current.slug)
      .slice(0, 8)
  }, [items, current])

  const runAction = async (fn: () => Promise<void>) => {
    setBusy(true)
    setActionMsg(null)
    try {
      await fn()
    } catch (e) {
      setActionMsg(e instanceof Error ? e.message : '操作失败')
    } finally {
      setBusy(false)
    }
  }

  const submitNew = () =>
    runAction(async () => {
      const body = newBody.trim()
      if (!body) {
        setActionMsg('内容不能为空')
        return
      }
      const created = await rememberMemory(body, newKind)
      await reload()
      setSelectedSlug(created.slug)
      setNewOpen(false)
      setNewBody('')
      setActionMsg('已记下')
    })

  const submitPromote = () =>
    runAction(async () => {
      if (!current) return
      const r = await promoteMemory(current.slug)
      await reload()
      // 晋升后状态变了，把筛选跟过去，否则这条会从当前列表里"消失"
      setStatus('promoted')
      setSelectedSlug(current.slug)
      setPromoteOpen(false)
      setActionMsg(r.compile === 'failed' ? '已转正，但编译失败（见日志）' : '已转正，编译产出待审批')
    })

  const submitForget = () =>
    runAction(async () => {
      if (!current) return
      const slug = current.slug
      await forgetMemory(slug)
      await reload()
      // 同理：撤回后切到"已撤回"，让用户看见结果而不是条目凭空消失
      setStatus('revoked')
      setSelectedSlug(slug)
      setForgetOpen(false)
      setActionMsg('已撤回')
    })

  return (
    <SplitView testId="memory-page">
      <SidePanel
        title="记忆"
        icon={<Brain className="size-4 text-muted-foreground" aria-hidden />}
        count={<Badge variant="secondary">{items.length}</Badge>}
        width="w-80"
        actions={
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-xs"
            data-testid="memory-new"
            onClick={() => {
              setNewBody('')
              setNewKind('fact')
              setNewOpen(true)
            }}
          >
            <Plus className="mr-1 size-3.5" />
            记一条
          </Button>
        }
        filters={
          <>
            <Input
              data-testid="memory-search"
              placeholder="搜索记忆…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="h-8 min-w-0 flex-1 text-xs"
            />
            <Select value={status || 'all'} onValueChange={(v) => setStatus(v === 'all' ? '' : v)}>
              <SelectTrigger
                data-testid="memory-status-select"
                className="h-8 w-[88px] px-2 text-[11px]"
              >
                <SelectValue>
                  {STATUSES.find((s) => s.value === status)?.label ?? '全部'}
                </SelectValue>
              </SelectTrigger>
              <SelectContent>
                {STATUSES.map((s) => (
                  <SelectItem
                    key={s.value || 'all'}
                    value={s.value || 'all'}
                    className="text-xs"
                    data-testid={`memory-status-opt-${s.value || 'all'}`}
                  >
                    {s.label}
                    <span className="ml-2 text-[10px] text-muted-foreground">
                      {statusCounts[s.value] ?? 0}
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={kind || 'all'} onValueChange={(v) => setKind(v === 'all' ? '' : v)}>
              <SelectTrigger
                data-testid="memory-kind-select"
                className="h-8 w-[86px] px-2 text-[11px]"
              >
                <SelectValue>
                  {KINDS.find((k) => k.value === kind)?.label ?? '全部类型'}
                </SelectValue>
              </SelectTrigger>
              <SelectContent>
                {KINDS.map((k) => (
                  <SelectItem
                    key={k.value || 'all'}
                    value={k.value || 'all'}
                    className="text-xs"
                    data-testid={`memory-kind-opt-${k.value || 'all'}`}
                  >
                    {k.label}
                    <span className="ml-2 text-[10px] text-muted-foreground">
                      {k.value ? (kindCounts[k.value] ?? 0) : Object.values(kindCounts).reduce((a, b) => a + b, 0)}
                    </span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </>
        }
        notice={
          <div className="flex items-center justify-between px-3 py-1 text-[11px] text-muted-foreground">
            <span data-testid="memory-count">{shown.length} 条</span>
            <span>
              待确认 {counts.auto} · 晋升 {counts.promoted} · 撤回 {counts.revoked}
            </span>
          </div>
        }
        bodyTestId="memory-list"
        bodyClassName="flex w-full flex-col gap-0.5 p-1.5"
        scrollBody={false}
      >
        {loading ? (
          <p className="px-2 py-2 text-sm text-muted-foreground">加载中…</p>
        ) : error ? (
          <p className="px-2 py-2 text-sm text-destructive">{error}</p>
        ) : shown.length === 0 ? (
          <p className="px-2 py-2 text-sm text-muted-foreground">没有匹配的记忆</p>
        ) : (
          shown.map((m) => (
            <Button
              key={m.slug}
              variant="ghost"
              data-testid={`memory-row-${m.slug}`}
              onClick={() => setSelectedSlug(m.slug)}
              className={cn(
                'flex h-auto w-full items-start justify-start gap-2 rounded-md px-2 py-1.5 text-left font-normal',
                current?.slug === m.slug
                  ? 'bg-primary/10 hover:bg-primary/15'
                  : 'hover:bg-accent'
              )}
            >
              <span
                className={cn(
                  'mt-1.5 size-2 shrink-0 rounded-full',
                  m.status === 'auto'
                    ? 'bg-amber-500'
                    : m.status === 'promoted'
                      ? 'bg-emerald-500'
                      : 'bg-muted-foreground/40'
                )}
                aria-hidden
              />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-xs">{firstLine(m.body) || m.slug}</span>
                <span className="block truncate text-[10px] text-muted-foreground">
                  {m.source ? `${m.source} · ` : ''}
                  {m.kind} · {fmtTime(m.created_at)}
                </span>
              </span>
            </Button>
          ))
        )}
      </SidePanel>

      <SplitMain>
        {!current ? (
          <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
            左侧选一条记忆
          </div>
        ) : (
          <Card data-testid="memory-detail" className="flex min-h-0 flex-1 flex-col overflow-hidden">
            <div className="flex flex-wrap items-center gap-2 border-b border-border px-5 py-3">
              <h1 className="min-w-0 truncate text-xl font-semibold">{current.slug}</h1>
              <Badge variant="secondary">{current.kind}</Badge>
              <Badge
                variant="outline"
                className={cn(
                  current.status === 'auto' && 'border-amber-500/60 text-amber-700',
                  current.status === 'promoted' && 'border-emerald-500/60 text-emerald-700'
                )}
              >
                {current.status}
              </Badge>
              <span className="text-[11px] text-muted-foreground">
                {current.source ? `来源：${current.source} · ` : ''}
                {fmtTime(current.created_at)} · {(current.body || '').length} 字
              </span>

              <div className="ml-auto flex items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  data-testid="memory-action-promote"
                  disabled={busy || current.status === 'promoted'}
                  onClick={() => setPromoteOpen(true)}
                >
                  <ArrowUpRight className="mr-1 size-4" />
                  晋升为文章
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  className="text-destructive"
                  data-testid="memory-action-forget"
                  disabled={busy || current.status === 'revoked'}
                  onClick={() => setForgetOpen(true)}
                >
                  <Trash2 className="mr-1 size-4" />
                  撤回
                </Button>
              </div>
            </div>

            {/* 同理不用 ScrollArea：Viewport 是 display:table，会把正文撑出卡片宽度不换行 */}
            <div className="min-h-0 flex-1 overflow-y-auto">
              <div className="w-full min-w-0 p-5">
                <p className="whitespace-pre-wrap break-words text-sm leading-relaxed">
                  {current.body || '（空）'}
                </p>

                {(current.related_concepts ?? []).length > 0 && (
                  <div className="mt-6">
                    <h2 className="mb-2 text-sm font-medium">相关概念</h2>
                    <div data-testid="memory-related" className="flex flex-wrap gap-2">
                      {(current.related_concepts ?? []).map((c) => (
                        <Button
                          key={c.slug}
                          size="sm"
                          variant="outline"
                          className="h-auto"
                          data-testid={`memory-related-${c.slug}`}
                          onClick={() => navigate(`/app/wiki?slug=${c.slug}`)}
                        >
                          {c.title}
                        </Button>
                      ))}
                    </div>
                  </div>
                )}

                {sameSource.length > 0 && (
                  <div className="mt-6">
                    <h2 className="mb-2 text-sm font-medium">
                      同源记忆
                      <span className="ml-2 text-[11px] font-normal text-muted-foreground">
                        {current.source}
                      </span>
                    </h2>
                    <div data-testid="memory-same-source" className="flex flex-col gap-1">
                      {sameSource.map((m) => (
                        <Button
                          key={m.slug}
                          variant="outline"
                          size="sm"
                          data-testid={`memory-same-source-${m.slug}`}
                          onClick={() => setSelectedSlug(m.slug)}
                          className="h-auto justify-start px-2 py-1 text-left text-xs font-normal"
                        >
                          <span className="truncate">{firstLine(m.body) || m.slug}</span>
                        </Button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>

            {actionMsg && (
              <p
                data-testid="memory-action-msg"
                className="border-t border-border px-5 py-2 text-xs text-muted-foreground"
              >
                {actionMsg}
              </p>
            )}
          </Card>
        )}
      </SplitMain>

      <Dialog open={newOpen} onOpenChange={setNewOpen}>
        <DialogContent data-testid="memory-new-dialog">
          <DialogHeader>
            <DialogTitle>记一条记忆</DialogTitle>
          </DialogHeader>
          <div className="flex items-center gap-2">
            {NEW_KINDS.map((k) => (
              <Button
                key={k}
                size="sm"
                variant={newKind === k ? 'secondary' : 'ghost'}
                className="h-7 px-2 text-[11px]"
                data-testid={`memory-new-kind-${k}`}
                onClick={() => setNewKind(k)}
              >
                {k}
              </Button>
            ))}
          </div>
          <Textarea
            data-testid="memory-new-input"
            value={newBody}
            onChange={(e) => setNewBody(e.target.value)}
            placeholder="要记住的偏好 / 事实 / 决策…"
            rows={6}
            className="font-mono text-xs"
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setNewOpen(false)}>
              取消
            </Button>
            <Button data-testid="memory-new-save" disabled={busy} onClick={submitNew}>
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog open={promoteOpen} onOpenChange={setPromoteOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>晋升为文章</AlertDialogTitle>
            <AlertDialogDescription>
              晋升 = 把这条记忆写成 <code>_promoted/{current?.slug}.md</code> 一篇<b>文章</b>，
              状态改为 promoted，并触发一次编译；编译产出的是<b>候选</b>，
              还得在知识库审核通过才算概念。撤回不可自动回退。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction data-testid="memory-promote-confirm" onClick={submitPromote}>
              确认晋升
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={forgetOpen} onOpenChange={setForgetOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>撤回记忆</AlertDialogTitle>
            <AlertDialogDescription>
              「{current?.slug}」会被软删除（status=revoked）：文件保留，但不再进图谱、不再被检索。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              data-testid="memory-forget-confirm"
              className="bg-destructive text-destructive-foreground"
              onClick={submitForget}
            >
              确认撤回
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SplitView>
  )
}




