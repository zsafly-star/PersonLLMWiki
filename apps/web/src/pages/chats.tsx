import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { chatVerdictBadge } from '@/lib/chat'
import { fetchChats, type ChatRow } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

// 状态 → 标签（与 traveler-svc web/routes.py _chat_status_label 对齐）
const STATUS_LABEL: Record<string, string> = {
  running: '运行中',
  pending: '排队中',
  interrupted: '中断',
  lost: '失败',
  done: '完成',
}

const STATUS_OPTIONS = [
  { value: 'all', label: '全部状态' },
  { value: 'attention', label: '待人工' },
  { value: 'running', label: '进行中' },
  { value: 'failed', label: '失败' },
  { value: 'done', label: '完成' },
] as const

function fmtDuration(ms: number | null): string {
  if (ms == null) return '—'
  const s = Math.max(0, Math.floor(ms / 1000))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  const rs = s % 60
  if (m < 60) return `${m}m${String(rs).padStart(2, '0')}s`
  const h = Math.floor(m / 60)
  const rm = m % 60
  return `${h}h${String(rm).padStart(2, '0')}m`
}

function fmtTs(ts: string): string {
  if (!ts) return '—'
  return ts.slice(5, 16).replace('T', ' ')
}

export default function ChatsPage() {
  const navigate = useNavigate()
  const [rows, setRows] = useState<ChatRow[]>([])
  const [total, setTotal] = useState(0)
  const [stepOptions, setStepOptions] = useState<string[]>([])
  const [roleOptions, setRoleOptions] = useState<{ id: string; name: string }[]>([])
  const [status, setStatus] = useState('all')
  const [step, setStep] = useState('all')
  const [role, setRole] = useState('all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  // 一次性：从全量列表派生 step / role 下拉选项（筛选不缩选项）
  useEffect(() => {
    let cancelled = false
    fetchChats()
      .then((list) => {
        if (cancelled) return
        const steps = Array.from(
          new Set(list.rows.map((r) => r.step).filter(Boolean))
        )
        const roles: { id: string; name: string }[] = []
        const seen = new Set<string>()
        for (const r of list.rows) {
          if (r.role_id && !seen.has(r.role_id)) {
            seen.add(r.role_id)
            roles.push({ id: r.role_id, name: r.role_name || r.role_id })
          }
        }
        setStepOptions(steps)
        setRoleOptions(roles)
      })
      .catch(() => {
        /* 选项派生失败不阻断列表 */
      })
    return () => {
      cancelled = true
    }
  }, [])

  // 列表随筛选参数走接口（原样传参，不做客户端假筛）
  useEffect(() => {
    let cancelled = false
    setLoading(true)
    fetchChats({
      status: status === 'all' ? undefined : status,
      step: step === 'all' ? undefined : step,
      role: role === 'all' ? undefined : role,
    })
      .then((list) => {
        if (cancelled) return
        setRows(list.rows)
        setTotal(list.total)
        setError(null)
      })
      .catch(() => {
        if (!cancelled) setError('加载会话失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [status, step, role])

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <h1 data-testid="chats-title" className="text-xl font-semibold">
        会话总览
      </h1>

      <div data-testid="chats-filters" className="flex flex-wrap gap-2">
        <Select value={status} onValueChange={setStatus}>
          <SelectTrigger data-testid="chats-filter-status" className="w-32">
            <SelectValue placeholder="全部状态" />
          </SelectTrigger>
          <SelectContent>
            {STATUS_OPTIONS.map((o) => (
              <SelectItem key={o.value} value={o.value}>
                {o.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select value={step} onValueChange={setStep}>
          <SelectTrigger data-testid="chats-filter-step" className="w-32">
            <SelectValue placeholder="全部工序" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部工序</SelectItem>
            {stepOptions.map((s) => (
              <SelectItem key={s} value={s}>
                {s}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select value={role} onValueChange={setRole}>
          <SelectTrigger data-testid="chats-filter-role" className="w-36">
            <SelectValue placeholder="全部角色" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">全部角色</SelectItem>
            {roleOptions.map((r) => (
              <SelectItem key={r.id} value={r.id}>
                {r.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <span data-testid="chats-total" className="self-center text-xs text-muted-foreground">
          共 {total} 条
        </span>
      </div>

      {loading ? (
        <p className="p-6 text-sm text-muted-foreground">加载中…</p>
      ) : error ? (
        <p className="p-6 text-sm text-destructive">{error}</p>
      ) : rows.length === 0 ? (
        <div
          data-testid="chats-empty"
          className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground"
        >
          暂无会话
        </div>
      ) : (
        <ScrollArea className="flex-1">
          <div data-testid="chats-list" className="flex flex-col gap-2">
            {rows.map((r) => {
              const verdict = chatVerdictBadge(r.verdict ?? undefined)
              return (
                <Card
                  key={r.id}
                  data-testid={`chat-row-${r.id}`}
                  className="cursor-pointer p-3 transition-colors hover:bg-accent/50"
                  onClick={() => navigate(`/chat/${encodeURIComponent(r.id)}`)}
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium">
                      {r.step || '主对话'}
                    </span>
                    <Badge variant="secondary">第 {r.round} 轮</Badge>
                    <Badge variant="outline">{r.role_name || r.role_id || '—'}</Badge>
                    <Badge data-testid={`chat-status-${r.id}`} variant="outline">
                      {STATUS_LABEL[r.status] ?? r.status}
                    </Badge>
                    <Badge data-testid={`chat-verdict-${r.id}`} variant={verdict.variant}>
                      {verdict.label}
                    </Badge>
                    <span
                      data-testid={`chat-duration-${r.id}`}
                      className="ml-auto text-xs tabular-nums text-muted-foreground"
                    >
                      {fmtDuration(r.duration_ms)}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                    <span className="min-w-0 flex-1 truncate">
                      {r.conclusion || '—'}
                    </span>
                    <span data-testid={`chat-started-${r.id}`}>{fmtTs(r.started_at)}</span>
                  </div>
                </Card>
              )
            })}
          </div>
        </ScrollArea>
      )}
    </div>
  )
}
