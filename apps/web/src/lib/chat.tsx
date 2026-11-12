import { useEffect, useRef, useState } from 'react'
import { fetchChatEvents, type ChatEvent } from '@/lib/api'
import { Badge } from '@/components/ui/badge'

// 会话共享模块（v1.7.0 R4a）：轮询 hook 与事件/结论/上一轮渲染，run.tsx 与 chat.tsx 复用。

export const TERMINAL_CHAT = new Set(['done', 'failed', 'interrupted'])

// §16.7 Q23：单一 timer + 隐藏暂停 + 退避 2s→4s→8s + 终态停止。
// R4a 增强（§17.4②）：终态会话进入时也拉一页历史（after_seq=0），之后不再轮询（A16）。
export function useEventPolling(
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
        if (!terminal) schedule(backoffRef.current)
      } catch {
        if (cancelled) return
        setError('事件加载失败')
        setLoading(false)
        if (!terminal) {
          backoffRef.current = Math.min(backoffRef.current * 2, 8000)
          schedule(backoffRef.current)
        }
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

    // 终态也拉一页历史（R4a A4），之后不再轮询（A16）
    void tick()
    if (!terminal) {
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

// 事件时间戳（O30：打印稿含时间戳）。ts 形如 '2026-11-11T11:00:01'，取时分秒；容错完整 ISO。
export function formatEventTs(ts?: string): string {
  if (!ts) return ''
  const t = ts.includes('T') ? ts.split('T')[1] : ts
  return t ? t.slice(0, 8) : ''
}

export function ChatEventRow({
  ev,
  testIdPrefix = 'run-event',
}: {
  ev: ChatEvent
  testIdPrefix?: string
}) {
  const p = ev.payload ?? {}
  const ts = formatEventTs(ev.ts)
  if (ev.type === 'text') {
    const role = String(p.role ?? 'assistant')
    const text = String(p.text ?? '')
    return (
      <div data-testid={`${testIdPrefix}-${ev.seq}`} className="mb-2 flex gap-2">
        <time
          data-testid={`event-time-${ev.seq}`}
          className="w-16 shrink-0 text-xs text-muted-foreground"
        >
          {ts}
        </time>
        <span className="w-16 shrink-0 text-xs font-medium text-muted-foreground">
          {role}
        </span>
        <span className="text-sm">{text}</span>
      </div>
    )
  }
  if (ev.type === 'final') {
    return (
      <div data-testid={`${testIdPrefix}-${ev.seq}`} className="mb-2 flex gap-2">
        <time
          data-testid={`event-time-${ev.seq}`}
          className="w-16 shrink-0 text-xs text-muted-foreground"
        >
          {ts}
        </time>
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
      data-testid={`${testIdPrefix}-${ev.seq}`}
      className="mb-1 flex gap-2 text-xs text-muted-foreground"
    >
      <time
        data-testid={`event-time-${ev.seq}`}
        className="w-16 shrink-0 text-xs text-muted-foreground"
      >
        {ts}
      </time>
      <span>
        [{ev.type}] {label}
      </span>
    </div>
  )
}

export function chatStatusLabel(c: { verdict?: string | null; status?: string | null }): string {
  if (c.verdict === 'pass') return '通过'
  if (c.verdict === 'fail') return '未通过'
  if (c.verdict === 'rework') return '退回重做'
  if (c.verdict === 'need_human') return '需人工'
  if (c.status === 'running') return '运行中'
  if (c.status === 'pending') return '未开始'
  if (c.status === 'interrupted') return '已中断'
  return c.status || '—'
}

// verdict → 徽章文案 + 语义 variant（颜色只取 shadcn Badge 的 theme token，§17.6）
export function chatVerdictBadge(verdict?: string): {
  label: string
  variant: 'default' | 'secondary' | 'destructive' | 'outline'
} {
  switch (verdict) {
    case 'pass':
      return { label: '通过', variant: 'default' }
    case 'fail':
      return { label: '未通过', variant: 'destructive' }
    case 'rework':
      return { label: '退回重做', variant: 'outline' }
    case 'need_human':
      return { label: '需人工', variant: 'outline' }
    default:
      return { label: verdict || '未判定', variant: 'secondary' }
  }
}

// 结论首句：与旧页 _first_sentence 一致（§11.2 / §17.6，按 。！？换行切，≤120 字）
export function firstSentence(text: string, limit = 120): string {
  if (!text) return ''
  let t = text
  for (const sep of ['。', '！', '？', '\n']) {
    if (t.includes(sep)) {
      t = t.split(sep)[0]
      break
    }
  }
  t = t.trim()
  return t.slice(0, limit) + (t.length > limit ? '…' : '')
}

export interface Conclusion {
  text: string
  evidence: string[]
}

// §17.6 结论规则：最后一条 final → 首句 + evidence 前 2；空则回退 verdict_raw。
export function conclusionOf(
  events: ChatEvent[],
  chat: { verdict_raw?: string | null },
): Conclusion {
  let text = ''
  let evidence: string[] = []

  const finalEv = [...events]
    .reverse()
    .find((e) => e.type === 'final' && e.payload && typeof e.payload === 'object')
  if (finalEv) {
    const p = finalEv.payload as Record<string, unknown>
    text = firstSentence(String(p.text ?? ''))
    const ev = p.evidence
    if (Array.isArray(ev)) evidence = ev.map((x) => String(x)).slice(0, 2)
  }

  if (!evidence.length || !text) {
    const raw = chat?.verdict_raw
    if (raw) {
      let parsed: Record<string, unknown> | null = null
      try {
        parsed = JSON.parse(raw)
      } catch {
        parsed = null
      }
      if (parsed && typeof parsed === 'object') {
        if (!evidence.length) {
          const ev = parsed.evidence
          if (Array.isArray(ev)) evidence = ev.map((x) => String(x)).slice(0, 2)
        }
        if (!text) text = firstSentence(String(parsed.summary ?? ''))
      }
    }
  }

  return { text, evidence }
}

export interface SummaryChatRow {
  id: string
  step: string
  round: number
  verdict?: string | null
  status?: string | null
  role?: string | null
  started_at?: string | null
  finished_at?: string | null
  conclusion?: string | null
  evidence?: string[] | null
}

// §17.6 上一轮：同 step、id 不同、round 小于当前，取 round 最大；主对话/找不到 → null
export function prevChatRow(
  rows: SummaryChatRow[],
  current: { id: string; step?: string; round?: number },
): SummaryChatRow | null {
  const step = current.step
  const round = current.round
  if (!step || round == null) return null
  const candidates = rows.filter(
    (r) => r.step === step && r.id !== current.id && r.round < round,
  )
  if (!candidates.length) return null
  return candidates.reduce((best, r) => (r.round > best.round ? r : best), candidates[0])
}
