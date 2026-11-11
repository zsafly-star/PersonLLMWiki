import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowLeft, Send } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  cancelTicket,
  decideTicketStep,
  fetchChatEvents,
  fetchTicketDetail,
  fetchTickets,
  resumeTicket,
  sendTicketMessage,
  skipTicketStep,
  startTicket,
  type ChatEvent,
  type TicketDetail,
  type TicketRow,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'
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
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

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

// ── 工单详情写操作 + 会话事件流（§16.4） ──

interface Signature {
  step?: string
  kind?: string // sign / fail / rework / need_human / skip / cancel
  note?: string
  reason?: string
}

interface TicketMeta {
  id?: string
  current_step?: string
  signatures?: Signature[]
}

const STEP_FLAG: Record<string, string> = {
  skipped: '免除',
  failed: '未通过',
  need_human: '需人工',
}

const TERMINAL_CHAT = new Set(['done', 'failed', 'interrupted'])

function stepSignatures(ticket: TicketMeta | undefined, step: string): Signature[] {
  return (ticket?.signatures ?? []).filter((s) => s.step === step)
}

function stepState(ticket: TicketMeta | undefined, step: string): string {
  const sigs = stepSignatures(ticket, step)
  if (sigs.some((s) => s.kind === 'skip')) return 'skipped'
  if (sigs.some((s) => s.kind === 'sign')) return 'done'
  const last = sigs[sigs.length - 1]
  if (last && (last.kind === 'fail' || last.kind === 'rework')) return 'failed'
  if (last && last.kind === 'need_human') return 'need_human'
  if (ticket?.current_step === step) return 'current'
  return 'todo'
}

function chatStatusLabel(c: { verdict?: string; status?: string }): string {
  if (c.verdict === 'pass') return '通过'
  if (c.verdict === 'fail') return '未通过'
  if (c.verdict === 'rework') return '退回重做'
  if (c.verdict === 'need_human') return '需人工'
  if (c.status === 'running') return '运行中'
  if (c.status === 'pending') return '未开始'
  if (c.status === 'interrupted') return '已中断'
  return c.status || '—'
}

// §16.7 Q23：单一 timer + 隐藏暂停 + 退避 2s→4s→8s + 终态停止
function useEventPolling(
  chatId: string | null,
  chatStatus: string | undefined,
  stage: string | undefined,
) {
  const [events, setEvents] = useState<ChatEvent[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const maxSeqRef = useRef(0)
  const backoffRef = useRef(2000)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const eventsRef = useRef<ChatEvent[]>([])

  useEffect(() => {
    setEvents([])
    setError(null)
    setLoading(true)
    eventsRef.current = []
    maxSeqRef.current = 0
    backoffRef.current = 2000

    let cancelled = false

    const clearTimer = () => {
      if (timerRef.current != null) {
        clearTimeout(timerRef.current)
        timerRef.current = null
      }
    }

    const terminal =
      !chatId || TERMINAL_CHAT.has(chatStatus ?? '') || stage === 'closed'

    const isHidden = () => document.visibilityState === 'hidden'

    function append(incoming: ChatEvent[]): boolean {
      const bySeq = new Map(eventsRef.current.map((e) => [e.seq, e]))
      let added = false
      for (const ev of incoming) {
        if (!bySeq.has(ev.seq)) {
          bySeq.set(ev.seq, ev)
          added = true
        }
      }
      const merged = [...bySeq.values()].sort((a, b) => a.seq - b.seq)
      eventsRef.current = merged
      if (merged.length) maxSeqRef.current = merged[merged.length - 1].seq
      setEvents(merged)
      return added
    }

    async function tick() {
      if (cancelled || isHidden()) return
      if (!chatId) return
      try {
        const evs = await fetchChatEvents(chatId, maxSeqRef.current, 100)
        if (cancelled || isHidden()) return
        const added = append(evs)
        backoffRef.current = added ? 2000 : Math.min(backoffRef.current * 2, 8000)
        setLoading(false)
        schedule(backoffRef.current)
      } catch {
        if (cancelled) return
        setError('事件加载失败')
        setLoading(false)
        backoffRef.current = Math.min(backoffRef.current * 2, 8000)
        schedule(backoffRef.current)
      }
    }

    function schedule(delay: number) {
      if (cancelled) return
      clearTimer()
      timerRef.current = setTimeout(() => {
        void tick()
      }, delay)
    }

    function onVisibility() {
      if (document.visibilityState === 'visible') {
        backoffRef.current = 2000
        clearTimer()
        void tick()
      } else {
        clearTimer()
      }
    }

    if (terminal) {
      setLoading(false)
    } else {
      void tick()
      document.addEventListener('visibilitychange', onVisibility)
    }

    return () => {
      cancelled = true
      clearTimer()
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [chatId, chatStatus, stage])

  return { events, loading, error }
}

function EventRow({ ev }: { ev: ChatEvent }) {
  const p = ev.payload ?? {}
  if (ev.type === 'text') {
    const role = String(p.role ?? 'assistant')
    const text = String(p.text ?? '')
    return (
      <div data-testid={`run-event-${ev.seq}`} className="mb-2 flex gap-2">
        <span className="w-16 shrink-0 text-xs font-medium text-muted-foreground">
          {role}
        </span>
        <span className="text-sm">{text}</span>
      </div>
    )
  }
  if (ev.type === 'final') {
    return (
      <div data-testid={`run-event-${ev.seq}`} className="mb-2 flex gap-2">
        <Badge variant="secondary" className="h-5 shrink-0">
          结论
        </Badge>
        <span className="text-sm">{String(p.text ?? p.summary ?? '')}</span>
      </div>
    )
  }
  const label =
    ev.type === 'tool_call'
      ? String(p.name ?? p.tool ?? '')
      : ev.type === 'tool_result'
        ? String(p.output ?? '')
        : ''
  return (
    <div
      data-testid={`run-event-${ev.seq}`}
      className="mb-1 text-xs text-muted-foreground"
    >
      [{ev.type}] {label}
    </div>
  )
}

function TicketDetailView({ id }: { id: string }) {
  const navigate = useNavigate()
  const [d, setD] = useState<TicketDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [activeChatId, setActiveChatId] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const [confirm, setConfirm] = useState<{
    title: string
    desc: string
    action: () => void
  } | null>(null)
  const [skipStep, setSkipStep] = useState<string | null>(null)
  const [skipReason, setSkipReason] = useState('')
  const [skipError, setSkipError] = useState<string | null>(null)
  const [failOpen, setFailOpen] = useState(false)
  const [failKind, setFailKind] = useState<'fail' | 'rework'>('rework')
  const [failReason, setFailReason] = useState('')
  const [failTarget, setFailTarget] = useState('')
  const [failError, setFailError] = useState<string | null>(null)
  const [composerText, setComposerText] = useState('')

  const eventsScrollRef = useRef<HTMLDivElement>(null)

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

  const ticket = d?.ticket as TicketMeta | undefined
  const stage = d?.stage
  const awaiting = d?.awaiting_human ?? null
  const routeSteps = d?.route?.steps ?? []
  const activeChat = d?.chats?.find((c) => c.id === activeChatId)
  const eventPoll = useEventPolling(activeChatId, activeChat?.status, stage)

  useEffect(() => {
    const el = eventsScrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [eventPoll.events.length])

  const refreshDetail = useCallback(async () => {
    try {
      setD(await fetchTicketDetail(id))
    } catch {
      // 复核失败保留当前视图，不覆盖
    }
  }, [id])

  // 写操作统一：发出后必须读取复核（A15），UI 状态以读取结果为准，不假成功
  const execWrite = useCallback(
    async (op: () => Promise<unknown>) => {
      setActionError(null)
      setBusy(true)
      try {
        await op()
        await refreshDetail()
      } catch (e) {
        setActionError(e instanceof Error ? e.message : '操作失败')
      } finally {
        setBusy(false)
      }
    },
    [refreshDetail],
  )

  if (loading) return <p className="p-6 text-sm text-muted-foreground">加载中…</p>
  if (error) return <p className="p-6 text-sm text-destructive">{error}</p>
  if (!d || !ticket) return null

  const title = d.demand?.title ?? ''
  const project = d.demand?.project ?? ''
  const actualSet = new Set(d.actual_path ?? [])

  const handleStart = () => execWrite(() => startTicket(id))
  const handleResume = () =>
    setConfirm({
      title: '继续执行',
      desc: '确认继续执行该工单？',
      action: () => execWrite(() => resumeTicket(id)),
    })
  const handleCancel = () =>
    setConfirm({
      title: '取消工单',
      desc: '取消后工单将不再执行，历史会话保留可查。确定取消？',
      action: () => execWrite(() => cancelTicket(id)),
    })

  const decidePass = () => {
    if (!awaiting) return
    execWrite(() => decideTicketStep(id, awaiting.step, { action: 'pass' }))
  }
  const decideOption = (label: string) => {
    if (!awaiting) return
    execWrite(() =>
      decideTicketStep(id, awaiting.step, { action: 'pass', reason: '选项：' + label }),
    )
  }
  const openFail = () => {
    setFailKind('rework')
    setFailReason('')
    setFailTarget('')
    setFailError(null)
    setFailOpen(true)
  }
  const submitFail = async () => {
    if (!awaiting) return
    const reason = failReason.trim()
    if (!reason) {
      setFailError('REASON_REQUIRED：退回/重做必须填写理由')
      return
    }
    const target = failTarget.trim()
    if (failKind === 'rework' && !target) {
      setFailError('BAD_TARGET：退回重做必须选择目标工序')
      return
    }
    setBusy(true)
    setFailError(null)
    try {
      await decideTicketStep(id, awaiting.step, { action: failKind, reason, target })
      setFailOpen(false)
      await refreshDetail()
    } catch (e) {
      setFailError(e instanceof Error ? e.message : '操作失败')
    } finally {
      setBusy(false)
    }
  }

  const openSkip = (step: string) => {
    setSkipStep(step)
    setSkipReason('')
    setSkipError(null)
  }
  const submitSkip = async () => {
    if (!skipStep) return
    const step = skipStep
    setBusy(true)
    setSkipError(null)
    try {
      await skipTicketStep(id, step, skipReason.trim())
      setSkipStep(null)
      setSkipReason('')
      await refreshDetail()
    } catch (e) {
      setSkipError(e instanceof Error ? e.message : '操作失败')
    } finally {
      setBusy(false)
    }
  }

  const sendMessage = () => {
    const text = composerText.trim()
    if (!text) return
    setComposerText('')
    execWrite(() => sendTicketMessage(id, text))
  }

  return (
    <div className="flex h-full w-full flex-col gap-5 p-4">
      <div className="flex flex-wrap items-center gap-3">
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

        <div className="ml-auto flex items-center gap-2">
          {stage === 'queued' && (
            <Button
              data-testid="run-action-start"
              size="sm"
              disabled={busy}
              onClick={handleStart}
            >
              开始执行
            </Button>
          )}
          {(stage === 'person_delivery' || stage === 'person_blocked') && (
            <Button
              data-testid="run-action-resume"
              size="sm"
              disabled={busy}
              onClick={handleResume}
            >
              继续
            </Button>
          )}
          {stage !== 'closed' && (
            <Button
              data-testid="run-action-cancel"
              size="sm"
              variant="destructive"
              disabled={busy}
              onClick={handleCancel}
            >
              取消
            </Button>
          )}
        </div>
      </div>

      {actionError && (
        <p data-testid="run-action-error" className="text-sm text-destructive">
          {actionError}
        </p>
      )}

      <div className="text-sm text-muted-foreground">
        {project && <span>项目 {project} · </span>}
        <span>路线 {d.route?.route ?? '—'}</span>
        <span> · 当前工序 {ticket.current_step || '—'}</span>
      </div>

      {awaiting && (
        <div
          data-testid="run-awaiting-banner"
          className="rounded-lg border border-amber-300 border-l-4 bg-amber-50 p-3"
        >
          <div className="text-sm font-semibold text-amber-700">
            待人工判断 · {awaiting.step}
          </div>
          <p data-testid="run-awaiting-question" className="mt-1 text-sm">
            {awaiting.question || '该工序的子会话请求人工判断。'}
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            {awaiting.options?.length ? (
              awaiting.options.map((label, i) => (
                <Button
                  key={i}
                  data-testid={`run-awaiting-option-${i}`}
                  size="sm"
                  disabled={busy}
                  onClick={() => decideOption(label)}
                >
                  {label}
                </Button>
              ))
            ) : (
              <>
                <Button
                  data-testid="run-awaiting-pass"
                  size="sm"
                  disabled={busy}
                  onClick={decidePass}
                >
                  通过
                </Button>
                <Button
                  data-testid="run-awaiting-fail"
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={openFail}
                >
                  退回（选工序 + 理由）
                </Button>
              </>
            )}
          </div>
        </div>
      )}

      <section>
        <h2 className="mb-2 text-sm font-medium">工序轨道</h2>
        <div data-testid="run-track" className="flex flex-wrap items-center gap-1.5">
          {(d.plan_path ?? []).map((step, i) => {
            const walked = actualSet.has(step)
            const last = i === (d.plan_path?.length ?? 0) - 1
            const st = stepState(ticket, step)
            const flag = STEP_FLAG[st]
            const isCurrent = ticket.current_step === step
            const canSkip =
              stage === 'working' && isCurrent && st !== 'done' && st !== 'skipped'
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
                {flag && (
                  <Badge variant="outline" data-testid="run-track-flag">
                    {flag}
                  </Badge>
                )}
                {canSkip && (
                  <Button
                    data-testid="run-skip"
                    variant="ghost"
                    size="sm"
                    className="h-6 px-1.5 text-xs"
                    onClick={() => openSkip(step)}
                  >
                    免除
                  </Button>
                )}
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
            <Card
              key={c.id}
              data-testid={`run-chat-${c.id}`}
              className={cn(
                'flex cursor-pointer items-center gap-2 p-3 transition-colors hover:bg-accent/50',
                activeChatId === c.id && 'border-primary',
              )}
              onClick={() => setActiveChatId(c.id)}
            >
              <span className="text-sm">{c.step || '主对话'}</span>
              <Badge variant="secondary">{chatStatusLabel(c)}</Badge>
            </Card>
          ))}
        </div>
      </section>

      {activeChat && (
        <section
          data-testid="run-events-panel"
          className="rounded-lg border"
        >
          <div className="flex items-center justify-between border-b p-3">
            <span className="text-sm font-medium">
              会话事件 · {activeChat.step || '主对话'}
            </span>
            <div className="flex items-center gap-2">
              <span className="text-xs text-muted-foreground">
                事件 {eventPoll.events.length} · 工具{' '}
                {eventPoll.events.filter((e) => e.type === 'tool_call').length}
              </span>
              <Badge variant="outline">{chatStatusLabel(activeChat)}</Badge>
            </div>
          </div>
          <div
            ref={eventsScrollRef}
            data-testid="run-events"
            className="max-h-80 overflow-y-auto p-3"
          >
            {eventPoll.loading && eventPoll.events.length === 0 ? (
              <p className="text-sm text-muted-foreground">加载中…</p>
            ) : eventPoll.error && eventPoll.events.length === 0 ? (
              <p className="text-sm text-destructive">{eventPoll.error}</p>
            ) : eventPoll.events.length === 0 ? (
              <p className="text-sm text-muted-foreground">暂无事件</p>
            ) : (
              eventPoll.events.map((ev) => <EventRow key={ev.seq} ev={ev} />)
            )}
          </div>
          {stage === 'working' && activeChat.status === 'running' && (
            <div
              data-testid="run-composer"
              className="flex items-end gap-2 border-t p-3"
            >
              <Textarea
                data-testid="run-composer-input"
                rows={1}
                placeholder="向运行中的会话追加指令（Ctrl+Enter 发送）"
                value={composerText}
                onChange={(e) => setComposerText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) sendMessage()
                }}
                className="min-h-0 flex-1"
              />
              <Button
                data-testid="run-composer-send"
                size="sm"
                disabled={busy}
                onClick={sendMessage}
              >
                <Send className="size-4" />
                发送
              </Button>
            </div>
          )}
        </section>
      )}

      <AlertDialog
        open={confirm != null}
        onOpenChange={(o) => {
          if (!o) setConfirm(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{confirm?.title}</AlertDialogTitle>
            <AlertDialogDescription>{confirm?.desc}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>再想想</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                const fn = confirm?.action
                setConfirm(null)
                if (fn) fn()
              }}
            >
              确认
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <Dialog
        open={skipStep != null}
        onOpenChange={(o) => {
          if (!o) {
            setSkipStep(null)
            setSkipError(null)
          }
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>免除工序 · {skipStep}</DialogTitle>
            <DialogDescription>
              免除后该工序直接跳过，理由将记录为偏离。
            </DialogDescription>
          </DialogHeader>
          <Textarea
            data-testid="run-skip-reason"
            placeholder="免除理由（必填）"
            value={skipReason}
            onChange={(e) => setSkipReason(e.target.value)}
          />
          {skipError && <p className="text-sm text-destructive">{skipError}</p>}
          <DialogFooter>
            <Button variant="outline" onClick={() => setSkipStep(null)}>
              取消
            </Button>
            <Button data-testid="run-skip-submit" disabled={busy} onClick={submitSkip}>
              确认免除
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={failOpen}
        onOpenChange={(o) => {
          if (!o) setFailOpen(false)
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>退回判定 · {awaiting?.step}</DialogTitle>
            <DialogDescription>
              选择退回方式与目标工序，并填写理由。
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-3">
            <Select
              value={failKind}
              onValueChange={(v) => setFailKind(v as 'fail' | 'rework')}
            >
              <SelectTrigger data-testid="run-fail-kind" className="w-full">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="rework">退回重做</SelectItem>
                <SelectItem value="fail">标记失败</SelectItem>
              </SelectContent>
            </Select>
            <Select value={failTarget} onValueChange={setFailTarget}>
              <SelectTrigger data-testid="run-fail-target" className="w-full">
                <SelectValue placeholder="目标工序（退回重做必选）" />
              </SelectTrigger>
              <SelectContent>
                {routeSteps.map((s) => (
                  <SelectItem key={s.id} value={s.id}>
                    {s.id}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Textarea
              data-testid="run-fail-reason"
              placeholder="退回/重做理由（必填）"
              value={failReason}
              onChange={(e) => setFailReason(e.target.value)}
            />
            {failError && <p className="text-sm text-destructive">{failError}</p>}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setFailOpen(false)}>
              取消
            </Button>
            <Button data-testid="run-fail-submit" disabled={busy} onClick={submitFail}>
              确认退回
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
