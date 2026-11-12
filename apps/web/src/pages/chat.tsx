import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { ArrowLeft, Copy, Printer } from 'lucide-react'
import {
  ChatEventRow,
  chatStatusLabel,
  chatVerdictBadge,
  conclusionOf,
  prevChatRow,
  useEventPolling,
} from '@/lib/chat'
import {
  fetchChatDetail,
  fetchRoles,
  fetchTicketSummary,
  sendTicketMessage,
  type ChatDetail,
  type RoleItem,
  type TicketSummary,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Separator } from '@/components/ui/separator'
import { Textarea } from '@/components/ui/textarea'

// v1.7.0 R4a · 会话详情页（chat_log.html 等价）：结论优先 / 事件流 / 续话 / 导出 MD / 打印 / 对比上一轮。

function formatDuration(started?: string | null, finished?: string | null): string {
  if (!started || !finished) return '—'
  const a = new Date(started).getTime()
  const b = new Date(finished).getTime()
  if (Number.isNaN(a) || Number.isNaN(b)) return '—'
  const s = Math.max(0, Math.floor((b - a) / 1000))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  if (h > 0) return `${h}h${m}m${sec}s`
  if (m > 0) return `${m}m${sec}s`
  return `${sec}s`
}

function buildMarkdown(
  chat: ChatDetail,
  roleName: string,
  conclusionText: string,
  badgeLabel: string,
  events: { seq: number; type: string; payload: Record<string, unknown> }[]
): string {
  const stepLabel = chat.step || '主对话'
  const lines = [
    `# 会话 ${chat.id} · ${stepLabel} · ${roleName || '—'}`,
    '',
    `**结论：${badgeLabel} — ${conclusionText || '—'}**`,
    '',
  ]
  for (const ev of events) {
    const p = ev.payload ?? {}
    if (ev.type === 'text') {
      lines.push(`${String(p.role ?? 'assistant')}: ${String(p.text ?? '')}`)
    } else if (ev.type === 'tool_call') {
      lines.push(`[tool] ${String(p.name ?? '')}`)
    } else if (ev.type === 'tool_result') {
      lines.push(`[tool] ${String(p.output ?? '').slice(0, 80)}`)
    } else if (ev.type === 'final') {
      lines.push(`[结论] ${String(p.text ?? p.summary ?? '')}`)
    } else {
      lines.push(`[${ev.type}]`)
    }
  }
  return lines.join('\n')
}

export default function ChatPage() {
  const { chatId } = useParams()
  const navigate = useNavigate()

  const [chat, setChat] = useState<ChatDetail | null>(null)
  const [summary, setSummary] = useState<TicketSummary | null>(null)
  const [roles, setRoles] = useState<RoleItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [draft, setDraft] = useState('')
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState<string | null>(null)
  const [compareOpen, setCompareOpen] = useState(false)

  const { events, loading: eventsLoading, error: eventsError } = useEventPolling(
    chatId ?? null,
    chat?.status,
    undefined
  )

  useEffect(() => {
    if (!chatId) return
    let cancelled = false
    ;(async () => {
      try {
        const [c, rs] = await Promise.all([
          fetchChatDetail(chatId),
          fetchRoles().catch(() => [] as RoleItem[]),
        ])
        if (cancelled) return
        setChat(c)
        setRoles(rs)
        if (c.ticket_id) {
          const s = await fetchTicketSummary(c.ticket_id).catch(() => null)
          if (!cancelled) setSummary(s)
        }
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e))
      } finally {
        if (!cancelled) setLoading(false)
      }
    })()
    return () => {
      cancelled = true
    }
  }, [chatId])

  const roleName = useMemo(
    () => roles.find((r) => r.id === chat?.role_id)?.name ?? chat?.role_id ?? '',
    [roles, chat]
  )
  const currentRow = summary?.chats.find((r) => r.id === chatId)
  const round = currentRow?.round
  const conclusion = useMemo(() => conclusionOf(events, chat ?? {}), [events, chat])
  const badge = chatVerdictBadge(chat?.verdict ?? undefined)
  const prev = useMemo(
    () =>
      chat
        ? prevChatRow(summary?.chats ?? [], {
            id: chat.id,
            step: chat.step ?? undefined,
            round,
          })
        : null,
    [chat, summary, round]
  )

  if (loading) {
    return <p className="p-6 text-sm text-muted-foreground">加载中…</p>
  }
  if (error || !chat) {
    return (
      <div className="p-6">
        <p className="text-sm text-destructive">{error || '会话不存在'}</p>
        <Button variant="outline" className="mt-4" onClick={() => navigate('/run')}>
          返回看板
        </Button>
      </div>
    )
  }

  const stepLabel = chat.step || '主对话'
  const backTo = chat.ticket_id
    ? `/app/run?ticket=${encodeURIComponent(chat.ticket_id)}`
    : '/app/run'

  async function handleSend() {
    if (!chat || !chat.ticket_id || !draft.trim() || sending) return
    setSending(true)
    setSendError(null)
    try {
      await sendTicketMessage(chat.ticket_id, draft.trim())
      setDraft('')
      // 写后复核：running 会话的轮询 hook 会在 5s 内 GET /events 拉回新 user 事件
    } catch (e) {
      setSendError(e instanceof Error ? e.message : String(e))
    } finally {
      setSending(false)
    }
  }

  function handleExport() {
    if (!chat) return
    const md = buildMarkdown(chat, roleName, conclusion.text, badge.label, events)
    const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${chat.id}.md`
    document.body.appendChild(a)
    a.click()
    a.remove()
    URL.revokeObjectURL(url)
  }

  const canSend = !!chat.ticket_id && chat.status === 'running'

  return (
    <div className="flex h-full flex-col">
      {/* 顶部操作栏（打印时隐藏） */}
      <div className="print-hidden flex items-center gap-2 border-b border-border px-4 py-2">
        <Button
          variant="ghost"
          size="sm"
          data-testid="chat-back"
          onClick={() => navigate(backTo)}
        >
          <ArrowLeft className="size-4" />
          返回工单
        </Button>
        <div className="ml-auto flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            data-testid="chat-compare"
            disabled={!prev}
            title={prev ? undefined : '没有可对比的上一轮'}
            onClick={() => setCompareOpen((v) => !v)}
          >
            对比上一轮
          </Button>
          <Button variant="outline" size="sm" data-testid="chat-export" onClick={handleExport}>
            <Copy className="size-4" />
            导出 MD
          </Button>
          <Button variant="outline" size="sm" data-testid="chat-print" onClick={() => window.print()}>
            <Printer className="size-4" />
            打印
          </Button>
        </div>
      </div>

      <ScrollArea className="flex-1">
        <div className="mx-auto max-w-4xl space-y-4 p-4">
          {/* ① 头部：标题 + 结论优先 + 元信息 */}
          <div>
            <h1 data-testid="chat-title" className="text-2xl font-semibold">
              会话 {chat.id}
              <span className="ml-2 text-base font-normal text-muted-foreground">
                · {stepLabel} · {roleName || '—'}
              </span>
            </h1>

            <Card className="mt-3 p-4">
              <div className="flex items-start gap-2">
                <Badge data-testid="chat-verdict" variant={badge.variant} className="shrink-0">
                  {badge.label}
                </Badge>
                <div className="min-w-0 flex-1">
                  <p data-testid="chat-conclusion" className="text-sm font-medium">
                    {conclusion.text || '尚无结论'}
                  </p>
                  {conclusion.evidence.length > 0 && (
                    <ul className="mt-1 space-y-0.5 text-xs text-muted-foreground">
                      {conclusion.evidence.map((ev, i) => (
                        <li key={i} data-testid={`chat-evidence-${i}`} className="truncate">
                          {ev}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            </Card>

            <dl
              data-testid="chat-meta"
              className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs text-muted-foreground"
            >
              <div className="flex gap-1">
                <dt>轮次</dt>
                <dd data-testid="chat-round" className="font-medium text-foreground">
                  {round ?? '—'}
                </dd>
              </div>
              <div className="flex gap-1">
                <dt>状态</dt>
                <dd data-testid="chat-status" className="font-medium text-foreground">
                  {chatStatusLabel(chat)}
                </dd>
              </div>
              <div className="flex gap-1">
                <dt>耗时</dt>
                <dd data-testid="chat-duration" className="font-medium text-foreground">
                  {formatDuration(chat.started_at, chat.finished_at)}
                </dd>
              </div>
              <div className="flex gap-1">
                <dt>工序</dt>
                <dd data-testid="chat-step" className="font-medium text-foreground">
                  {stepLabel}
                </dd>
              </div>
              <div className="flex gap-1">
                <dt>角色</dt>
                <dd data-testid="chat-role" className="font-medium text-foreground">
                  {roleName || '—'}
                </dd>
              </div>
            </dl>
          </div>

          {/* ⑥ 对比上一轮 */}
          {compareOpen && prev && (
            <div data-testid="chat-compare-panel" className="grid grid-cols-2 gap-3">
              <Card className="p-3" data-testid="chat-compare-prev">
                <p className="text-xs font-semibold text-muted-foreground">上一轮</p>
                <div className="mt-2 flex items-center gap-2">
                  <Badge variant={chatVerdictBadge(prev.verdict ?? undefined).variant}>
                    {chatVerdictBadge(prev.verdict ?? undefined).label}
                  </Badge>
                  <span className="text-sm">{prev.conclusion || '—'}</span>
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  {prev.finished_at || prev.started_at || ''}
                </p>
              </Card>
              <Card className="p-3" data-testid="chat-compare-current">
                <p className="text-xs font-semibold text-muted-foreground">当前</p>
                <div className="mt-2 flex items-center gap-2">
                  <Badge variant={badge.variant}>{badge.label}</Badge>
                  <span className="text-sm">{conclusion.text || '—'}</span>
                </div>
                <p className="mt-1 text-xs text-muted-foreground">
                  {chat.finished_at || chat.started_at || ''}
                </p>
              </Card>
            </div>
          )}

          <Separator />

          {/* ② 事件流 */}
          <div>
            <h2 className="mb-2 text-sm font-semibold">事件流</h2>
            <div data-testid="chat-events" className="space-y-1">
              {eventsError ? (
                <p className="text-sm text-destructive">{eventsError}</p>
              ) : events.length === 0 && eventsLoading ? (
                <p className="text-sm text-muted-foreground">加载事件…</p>
              ) : events.length === 0 ? (
                <p className="text-sm text-muted-foreground">暂无事件</p>
              ) : (
                events.map((ev) => (
                  <ChatEventRow key={ev.seq} ev={ev} testIdPrefix="chat-event" />
                ))
              )}
            </div>
          </div>

          {/* ③ composer（续话，仅运行中工单会话） */}
          {canSend && (
            <div data-testid="chat-composer" className="print-hidden space-y-2">
              <Separator />
              <Textarea
                data-testid="chat-composer-input"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                    e.preventDefault()
                    void handleSend()
                  }
                }}
                placeholder="追加指令（Ctrl/Cmd+Enter 发送）"
                rows={2}
              />
              {sendError && (
                <p data-testid="chat-composer-error" className="text-sm text-destructive">
                  {sendError}
                </p>
              )}
              <Button
                data-testid="chat-composer-send"
                size="sm"
                disabled={sending || !draft.trim()}
                onClick={() => void handleSend()}
              >
                {sending ? '发送中…' : '发送'}
              </Button>
            </div>
          )}
        </div>
      </ScrollArea>
    </div>
  )
}
