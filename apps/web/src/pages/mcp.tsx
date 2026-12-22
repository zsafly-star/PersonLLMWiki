import { useEffect, useMemo, useState } from 'react'
import { ChevronDown, Plug, Server } from 'lucide-react'
import { fetchMcpServers, type McpServerItem } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import ListShell from '@/components/composed/ListShell'
import { CARD_RATIO_CLASS } from '@/components/composed/tokens'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

type Filter = 'all' | 'installed' | 'available'

const TOOL_PREVIEW_COUNT = 3

// v1.9.0 P2b：MCP 也做成 Hub 卡片——一台服务器一张卡，区分已启用 / 未配置。
export default function McpPage() {
  const [items, setItems] = useState<McpServerItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [search, setSearch] = useState('')
  const [toolDialogName, setToolDialogName] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchMcpServers()
      .then((r) => {
        if (!cancelled) setItems(r.items ?? [])
      })
      .catch(() => {
        if (!cancelled) setError('加载 MCP 清单失败')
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
    return items.filter((s) => {
      if (filter === 'installed' && !s.installed) return false
      if (filter === 'available' && s.installed) return false
      if (!kw) return true
      return (
        s.name.toLowerCase().includes(kw) ||
        s.endpoint.toLowerCase().includes(kw) ||
        s.source.toLowerCase().includes(kw) ||
        (s.tool_names ?? []).some((n) => n.toLowerCase().includes(kw))
      )
    })
  }, [items, filter, search])

  const installed = items.filter((s) => s.installed).length
  const toolDialogServer = toolDialogName
    ? items.find((s) => s.name === toolDialogName) ?? null
    : null

  return (
    <div data-testid="mcp-page" className="flex h-full w-full flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2">
          <Plug className="size-5 text-muted-foreground" aria-hidden />
          <h1 className="text-xl font-semibold">MCP</h1>
          <Badge variant="secondary" data-testid="mcp-count-installed">
            已启用 {installed}
          </Badge>
          <Badge variant="outline" data-testid="mcp-count-available">
            未配置 {items.length - installed}
          </Badge>
        </div>
        <Input
          data-testid="mcp-search"
          placeholder="搜索服务器 / 地址…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="ml-auto h-8 w-56 text-xs"
        />
      </div>

      <div className="flex flex-wrap items-center gap-1">
        {(
          [
            ['all', '全部'],
            ['installed', '已启用'],
            ['available', '未配置'],
          ] as [Filter, string][]
        ).map(([value, label]) => (
          <Button
            key={value}
            size="sm"
            variant={filter === value ? 'secondary' : 'ghost'}
            className="h-6 px-2 text-[11px]"
            data-testid={`mcp-filter-${value}`}
            onClick={() => setFilter(value)}
          >
            {label}
          </Button>
        ))}
        <span className="ml-2 text-[11px] text-muted-foreground">
          来源：DSH profile · 随包 seed
        </span>
      </div>

      <ListShell
        loading={loading}
        error={error}
        isEmpty={shown.length === 0}
        emptyText="没有匹配的服务器"
        layout="grid"
        bodyTestId="mcp-grid"
      >
        {shown.map((s) => (
          <Card
            key={s.name}
            data-testid={`mcp-card-${s.name}`}
            className={cn(
              // 与产物页同一套卡片比例（tokens.ts）
              CARD_RATIO_CLASS,
              'overflow-hidden transition-colors hover:bg-accent/40',
              !s.installed && 'border-dashed'
            )}
          >
            <div className="flex items-start gap-2">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted">
                <Server className="size-4 text-muted-foreground" aria-hidden />
              </div>
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-semibold" title={s.name}>
                  {s.name}
                </p>
                <p className="truncate text-[11px] text-muted-foreground">{s.source}</p>
              </div>
              <Badge
                variant={s.installed ? 'secondary' : 'outline'}
                className={cn(!s.installed && 'border-amber-500/50 text-amber-700')}
              >
                {s.installed ? '已启用' : '未配置'}
              </Badge>
            </div>

            <div className="flex items-center gap-2">
              <Badge variant="outline" className="text-[10px]">
                {s.transport}
              </Badge>
              {typeof s.tools === 'number' && (
                <span className="text-[11px] text-muted-foreground">{s.tools} 个工具</span>
              )}
            </div>

            {(s.tool_names ?? []).length > 0 && (
              <div className="flex min-w-0 flex-col gap-1" data-testid={`mcp-tools-${s.name}`}>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[10px] font-medium text-muted-foreground">工具清单</span>
                  {s.tool_names.length > TOOL_PREVIEW_COUNT && (
                    <button
                      type="button"
                      data-testid={`mcp-tools-more-${s.name}`}
                      className="inline-flex shrink-0 items-center gap-0.5 rounded-sm text-[10px] text-muted-foreground transition-colors hover:text-foreground"
                      onClick={() => setToolDialogName(s.name)}
                    >
                      更多 {s.tool_names.length - TOOL_PREVIEW_COUNT}
                      <ChevronDown className="size-3" aria-hidden />
                    </button>
                  )}
                </div>
                <div className="flex min-w-0 items-center gap-1 overflow-hidden">
                  {s.tool_names.slice(0, TOOL_PREVIEW_COUNT).map((tool) => (
                    <span
                      key={tool}
                      className="max-w-[120px] shrink-0 truncate rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"
                      title={tool}
                    >
                      {tool}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <p
              className="truncate font-mono text-[11px] text-muted-foreground"
              title={s.endpoint}
            >
              {s.endpoint || '（无地址）'}
            </p>

            {s.note && (
              <p className="line-clamp-1 text-[11px] text-muted-foreground/80" title={s.note}>
                {s.note}
              </p>
            )}
          </Card>
        ))}
      </ListShell>

      <p className="text-[11px] text-muted-foreground">
        已启用 = 能在这台机器的配置里找到；未配置 = 只随包提供。写操作（启用/停用）下一步再接。
      </p>

      <Dialog
        open={toolDialogServer !== null}
        onOpenChange={(open) => {
          if (!open) setToolDialogName(null)
        }}
      >
        <DialogContent className="max-w-xl" data-testid="mcp-tools-dialog">
          {toolDialogServer && (
            <>
              <DialogHeader>
                <DialogTitle>
                  {toolDialogServer.name} · 工具清单（{toolDialogServer.tool_names.length}）
                </DialogTitle>
                <DialogDescription className="truncate font-mono text-xs">
                  {toolDialogServer.endpoint || toolDialogServer.source}
                </DialogDescription>
              </DialogHeader>
              <div className="grid max-h-[55vh] grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
                {toolDialogServer.tool_names.map((tool) => (
                  <code
                    key={tool}
                    className="truncate rounded bg-muted px-2 py-1 font-mono text-xs text-foreground"
                    title={tool}
                  >
                    {tool}
                  </code>
                ))}
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
