import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowLeft } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  fetchTicketDetail,
  fetchTickets,
  type TicketDetail,
  type TicketRow,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'

// 阶段码 → 标签（§15.3 实核 stage.py STAGE_LABELS，顺序与 §15.3 一致）
const STAGES = [
  { code: 'closed', label: '已收口' },
  { code: 'person_delivery', label: '投递失败' },
  { code: 'person_answer', label: '待人工判断' },
  { code: 'person_review', label: '待验收' },
  { code: 'person_blocked', label: '阻塞 · 失败' },
  { code: 'queued', label: '排队中' },
  { code: 'idle', label: '等待触发' },
  { code: 'working', label: '执行中' },
] as const

export default function RunPage() {
  const [searchParams] = useSearchParams()
  const ticketId = searchParams.get('ticket')
  return ticketId ? <TicketDetailView id={ticketId} /> : <TicketBoard />
}

function Chip({
  label,
  count,
  active,
  testId,
  onClick,
}: {
  label: string
  count: number
  active: boolean
  testId: string
  onClick: () => void
}) {
  return (
    <Button
      variant={active ? 'default' : 'outline'}
      size="sm"
      data-testid={testId}
      className="h-7 gap-1.5 px-2.5 text-xs"
      onClick={onClick}
    >
      <span>{label}</span>
      <span className={cn('tabular-nums', active ? 'opacity-80' : 'text-muted-foreground')}>
        {count}
      </span>
    </Button>
  )
}

function TicketBoard() {
  const navigate = useNavigate()
  const [rows, setRows] = useState<TicketRow[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [active, setActive] = useState<string>('all')

  useEffect(() => {
    let cancelled = false
    fetchTickets()
      .then((r) => {
        if (!cancelled) setRows(r.items ?? [])
      })
      .catch(() => {
        if (!cancelled) setError('加载工单失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const counts = useMemo(() => {
    const m: Record<string, number> = {}
    for (const r of rows) m[r.stage] = (m[r.stage] ?? 0) + 1
    return m
  }, [rows])

  const filtered = useMemo(
    () => (active === 'all' ? rows : rows.filter((r) => r.stage === active)),
    [rows, active],
  )

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <h1 data-testid="run-title" className="text-xl font-semibold">
        工单看板
      </h1>

      <div data-testid="run-chips" className="flex flex-wrap gap-2">
        <Chip
          label="全部"
          count={rows.length}
          active={active === 'all'}
          testId="run-chip-all"
          onClick={() => setActive('all')}
        />
        {STAGES.map((s) => (
          <Chip
            key={s.code}
            label={s.label}
            count={counts[s.code] ?? 0}
            active={active === s.code}
            testId={`run-chip-${s.code}`}
            onClick={() => setActive(s.code)}
          />
        ))}
      </div>

      {loading ? (
        <p className="p-6 text-sm text-muted-foreground">加载中…</p>
      ) : error ? (
        <p className="p-6 text-sm text-destructive">{error}</p>
      ) : filtered.length === 0 ? (
        <div
          data-testid="run-empty"
          className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground"
        >
          暂无工单
        </div>
      ) : (
        <ScrollArea className="flex-1">
          <div data-testid="run-list" className="flex flex-col gap-2">
            {filtered.map((r) => (
              <Card
                key={r.id}
                data-testid={`ticket-${r.id}`}
                className="cursor-pointer p-4 transition-colors hover:bg-accent/50"
                onClick={() => navigate(`/run?ticket=${encodeURIComponent(r.id)}`)}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-medium">{r.title}</span>
                  <Badge variant="secondary">{r.id}</Badge>
                  <Badge variant="outline">{r.stage_label}</Badge>
                </div>
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                  {r.project && <span>{r.project}</span>}
                  <span>路线 {r.route}</span>
                  <span>当前工序 {r.current_step || '—'}</span>
                  <span>{r.created_at}</span>
                </div>
              </Card>
            ))}
          </div>
        </ScrollArea>
      )}
    </div>
  )
}

function TicketDetailView({ id }: { id: string }) {
  const navigate = useNavigate()
  const [d, setD] = useState<TicketDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    fetchTicketDetail(id)
      .then((x) => {
        if (!cancelled) setD(x)
      })
      .catch(() => {
        if (!cancelled) setError('加载工单详情失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [id])

  if (loading) return <p className="p-6 text-sm text-muted-foreground">加载中…</p>
  if (error) return <p className="p-6 text-sm text-destructive">{error}</p>
  if (!d) return null

  const ticket = d.ticket as { id?: string; current_step?: string }
  const title = d.demand?.title ?? ''
  const project = d.demand?.project ?? ''
  const actualSet = new Set(d.actual_path ?? [])
  const awaiting = d.awaiting_human != null

  return (
    <div className="flex h-full w-full flex-col gap-5 p-4">
      <div className="flex items-center gap-3">
        <Button
          variant="ghost"
          size="icon"
          data-testid="run-back"
          className="size-8 shrink-0"
          aria-label="返回看板"
          onClick={() => navigate('/run')}
        >
          <ArrowLeft className="size-4" />
        </Button>
        <h1 data-testid="run-detail-title" className="text-xl font-semibold">
          {title}
        </h1>
        <Badge variant="secondary">{ticket.id}</Badge>
        <Badge variant="outline">{d.stage_label}</Badge>
        {awaiting && (
          <Badge data-testid="run-awaiting" variant="outline">
            待人工判断
          </Badge>
        )}
      </div>

      <div className="text-sm text-muted-foreground">
        {project && <span>项目 {project} · </span>}
        <span>路线 {d.route?.route ?? '—'}</span>
        <span> · 当前工序 {ticket.current_step || '—'}</span>
      </div>

      <section>
        <h2 className="mb-2 text-sm font-medium">工序轨道</h2>
        <div data-testid="run-track" className="flex flex-wrap items-center gap-1.5">
          {(d.plan_path ?? []).map((step, i) => {
            const walked = actualSet.has(step)
            const last = i === (d.plan_path?.length ?? 0) - 1
            return (
              <div key={`${step}-${i}`} className="flex items-center gap-1.5">
                <span
                  data-testid="run-track-node"
                  className={cn(
                    'rounded-md border px-2 py-1 text-xs',
                    walked
                      ? 'border-primary bg-primary/10 text-primary'
                      : 'border-border text-muted-foreground',
                  )}
                >
                  {step}
                </span>
                {!last && <span className="text-xs text-muted-foreground">→</span>}
              </div>
            )
          })}
        </div>
      </section>

      {(d.deviations?.length ?? 0) > 0 && (
        <section>
          <h2 className="mb-2 text-sm font-medium">偏离记录</h2>
          <div data-testid="run-deviations" className="flex flex-wrap gap-2">
            {d.deviations.map((dev, i) => {
              const x = dev as { action?: string; reason?: string }
              return (
                <Badge key={i} variant="outline">
                  {x.action}：{x.reason || ''}
                </Badge>
              )
            })}
          </div>
        </section>
      )}

      <section>
        <h2 className="mb-2 text-sm font-medium">会话（{d.chats?.length ?? 0}）</h2>
        <div data-testid="run-chats" className="flex flex-col gap-2">
          {(d.chats ?? []).map((c) => (
            <Card key={c.id} className="flex items-center gap-2 p-3">
              <span className="text-sm">{c.step || '主对话'}</span>
              <Badge variant="secondary">{c.status ?? '—'}</Badge>
            </Card>
          ))}
        </div>
      </section>
    </div>
  )
}
