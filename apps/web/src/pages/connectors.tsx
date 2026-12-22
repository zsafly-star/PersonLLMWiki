// 接入（v1.14.0）：把「来源」做成插件——内置（公众号/网页/文档）+ 外部命令（企业微信）。
// 页面只负责配置与触发；取回与入库都在后端（插件只交出 path/bytes/markdown）。
import { useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Building2,
  Cable,
  FileText,
  Globe,
  MessageCircle,
  Package,
  Play,
  RefreshCw,
  Settings2,
} from 'lucide-react'
import {
  fetchPlugins,
  savePluginConfig,
  syncPlugin,
  testPlugin,
  type PluginConfigProp,
  type PluginInfo,
} from '@/lib/api'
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
import { CARD_GRID_CLASS, CARD_RATIO_CLASS } from '@/components/composed/tokens'
import { cn } from '@/lib/utils'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

const ICONS: Record<string, typeof Package> = {
  'message-circle': MessageCircle,
  globe: Globe,
  'file-text': FileText,
  'building-2': Building2,
  package: Package,
}

/** 有没有可配置项——空 schema 的插件不该出现配置按钮 */
function hasConfig(p: PluginInfo): boolean {
  return Object.keys(p.config_schema?.properties ?? {}).length > 0
}

type Draft = Record<string, string>

function statusOf(p: PluginInfo): { label: string; variant: 'secondary' | 'outline' } {
  if (!p.enabled) return { label: '已停用', variant: 'outline' }
  if (!p.configured) return { label: '待配置', variant: 'outline' }
  return { label: '已就绪', variant: 'secondary' }
}

function initialDraft(p: PluginInfo): Draft {
  const draft: Draft = {}
  for (const [name, spec] of Object.entries(p.config_schema.properties)) {
    const value = p.config[name]
    if (spec['x-secret']) {
      draft[name] = spec['x-has-value'] ? '***' : ''
    } else if (value !== undefined && value !== null) {
      draft[name] = String(value)
    } else if (spec.default !== undefined) {
      draft[name] = String(spec.default)
    } else {
      draft[name] = ''
    }
  }
  return draft
}

function Field({
  name,
  spec,
  value,
  onChange,
}: {
  name: string
  spec: PluginConfigProp
  value: string
  onChange: (v: string) => void
}) {
  const label = spec.title || name
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs font-medium">{label}</span>
      {spec.enum ? (
        <Select value={value} onValueChange={onChange}>
          <SelectTrigger className="h-8 text-xs" data-testid={`plugin-field-${name}`}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {spec.enum.map((opt) => (
              <SelectItem key={opt} value={opt} className="text-xs">
                {opt}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : (
        <Input
          data-testid={`plugin-field-${name}`}
          type={spec['x-secret'] ? 'password' : spec.type === 'integer' ? 'number' : 'text'}
          value={value}
          placeholder={spec['x-secret'] ? '已保存则显示 ***，留空表示不修改' : ''}
          onChange={(e) => onChange(e.target.value)}
          className="h-8 text-xs"
        />
      )}
      {spec.description && (
        <span className="text-[11px] text-muted-foreground">{spec.description}</span>
      )}
    </label>
  )
}

export default function ConnectorsPage() {
  const navigate = useNavigate()
  const [items, setItems] = useState<PluginInfo[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [editing, setEditing] = useState<PluginInfo | null>(null)
  const [draft, setDraft] = useState<Draft>({})
  const [busy, setBusy] = useState<string | null>(null)
  const [notice, setNotice] = useState<Record<string, string>>({})

  // 取数用 promise 回调，不把 setState 直接写进 effect 体（react-hooks/set-state-in-effect）
  useEffect(() => {
    let cancelled = false
    fetchPlugins()
      .then((r) => {
        if (!cancelled) setItems(r.items)
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : '加载接入列表失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const load = async () => {
    setLoading(true)
    try {
      const r = await fetchPlugins()
      setItems(r.items)
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载接入列表失败')
    } finally {
      setLoading(false)
    }
  }

  const openConfig = (p: PluginInfo) => {
    setEditing(p)
    setDraft(initialDraft(p))
  }

  const save = async () => {
    if (!editing) return
    setBusy('save')
    try {
      const payload: Record<string, unknown> = {}
      for (const [name, value] of Object.entries(draft)) {
        const spec = editing.config_schema.properties[name] || {}
        if (spec.type === 'integer') payload[name] = Number(value) || 0
        else payload[name] = value
      }
      const updated = await savePluginConfig(editing.id, payload)
      setItems((list) => list.map((p) => (p.id === updated.id ? updated : p)))
      setEditing(null)
      setNotice((n) => ({ ...n, [updated.id]: '配置已保存' }))
    } catch (e) {
      setNotice((n) => ({ ...n, [editing.id]: e instanceof Error ? e.message : '保存失败' }))
    } finally {
      setBusy(null)
    }
  }

  const runTest = async (p: PluginInfo) => {
    setBusy(`test:${p.id}`)
    try {
      const r = await testPlugin(p.id)
      const detail = r.detail as { detail?: string } | string
      const text = typeof detail === 'string' ? detail : detail?.detail ?? '可用'
      setNotice((n) => ({ ...n, [p.id]: text }))
    } catch (e) {
      setNotice((n) => ({ ...n, [p.id]: e instanceof Error ? e.message : '测试失败' }))
    } finally {
      setBusy(null)
    }
  }

  const runSync = async (p: PluginInfo) => {
    setBusy(`sync:${p.id}`)
    try {
      const r = await syncPlugin(p.id)
      setNotice((n) => ({
        ...n,
        [p.id]: `同步完成：导入 ${r.imported}，跳过重复 ${r.skipped}，失败 ${r.failed}`,
      }))
    } catch (e) {
      setNotice((n) => ({ ...n, [p.id]: e instanceof Error ? e.message : '同步失败' }))
    } finally {
      setBusy(null)
    }
  }

  const editable = useMemo(
    () => (editing ? Object.entries(editing.config_schema.properties) : []),
    [editing]
  )

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="text-xl font-semibold">接入</h1>
        <span className="text-xs text-muted-foreground">
          把外部来源做成插件：内置的公众号/网页/文档，外部命令型的企业微信
        </span>
        <Button
          size="sm"
          variant="outline"
          className="ml-auto h-8 px-2 text-xs"
          data-testid="connectors-refresh"
          onClick={() => void load()}
        >
          <RefreshCw className="mr-1 size-3.5" aria-hidden />
          刷新
        </Button>
      </div>

      {loading ? (
        <p data-testid="connectors-loading" className="text-sm text-muted-foreground">
          加载中…
        </p>
      ) : error ? (
        <p data-testid="connectors-error" className="text-sm text-destructive">
          {error}
        </p>
      ) : (
        <div
          className={CARD_GRID_CLASS}
          data-testid="connectors-grid"
        >
          {items.map((p) => {
            const Icon = ICONS[p.icon] ?? Package
            const status = statusOf(p)
            return (
              <Card
                key={p.id}
                data-testid={`connector-card-${p.id}`}
                className={cn(CARD_RATIO_CLASS, 'gap-3')}
              >
                <div className="flex items-start gap-2">
                  <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted">
                    <Icon className="size-4 text-muted-foreground" aria-hidden />
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium">{p.name}</span>
                      {p.builtin && (
                        <Badge variant="outline" className="px-1.5 text-[10px]">
                          内置
                        </Badge>
                      )}
                    </div>
                    <p className="truncate text-[11px] text-muted-foreground">{p.id}</p>
                  </div>
                  <Badge
                    variant={status.variant}
                    className="px-1.5 text-[10px]"
                    data-testid={`connector-status-${p.id}`}
                  >
                    {status.label}
                  </Badge>
                </div>

                <p className="line-clamp-2 text-xs text-muted-foreground">{p.description}</p>
                {notice[p.id] && (
                  <p
                    className="line-clamp-2 text-[11px] text-muted-foreground"
                    data-testid={`connector-notice-${p.id}`}
                  >
                    {notice[p.id]}
                  </p>
                )}

                <div className="mt-auto flex flex-wrap items-center gap-1">
                  {/* 按钮由清单驱动：有可配置项才给「配置」，声明了 test/sync 才给对应按钮。
                      内置接入器（capabilities 只有 import）不该出现点开是空白的配置框。 */}
                  {hasConfig(p) && (
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-8 px-2 text-xs"
                      data-testid={`connector-config-${p.id}`}
                      onClick={() => openConfig(p)}
                    >
                      <Settings2 className="mr-1 size-3.5" aria-hidden />
                      配置
                    </Button>
                  )}
                  {p.capabilities.includes('test') && (
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-8 px-2 text-xs"
                      data-testid={`connector-test-${p.id}`}
                      disabled={busy === `test:${p.id}`}
                      onClick={() => void runTest(p)}
                    >
                      <Play className="mr-1 size-3.5" aria-hidden />
                      测试
                    </Button>
                  )}
                  {p.capabilities.includes('sync') && (
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-8 px-2 text-xs"
                      data-testid={`connector-sync-${p.id}`}
                      disabled={busy === `sync:${p.id}`}
                      onClick={() => void runSync(p)}
                    >
                      <RefreshCw className="mr-1 size-3.5" aria-hidden />
                      同步
                    </Button>
                  )}
                  {p.builtin && !hasConfig(p) && (
                    <>
                      <span
                        className="text-[11px] text-muted-foreground"
                        data-testid={`connector-hint-${p.id}`}
                      >
                        内置接入器 · 无需配置
                      </span>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-8 px-2 text-xs"
                        data-testid={`connector-goto-${p.id}`}
                        onClick={() => navigate('/artifact')}
                      >
                        去导入
                      </Button>
                    </>
                  )}
                </div>
              </Card>
            )
          })}
        </div>
      )}

      <p className="text-[11px] text-muted-foreground">
        <Cable className="mr-1 inline size-3" aria-hidden />
        插件目录：resource/plugins/&lt;id&gt;/plugin.json；外部命令插件按 stdin/stdout JSON 与宿主对话，配置里的密钥只加密落盘、接口只回 ***。
      </p>

      <Dialog open={editing !== null} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent data-testid="connector-config-dialog">
          <DialogHeader>
            <DialogTitle>配置 {editing?.name}</DialogTitle>
          </DialogHeader>
          {editable.length === 0 ? (
            <p className="text-xs text-muted-foreground">这个插件没有可配置项（内置接入器）。</p>
          ) : (
            <div className="flex flex-col gap-3">
              {editable.map(([name, spec]) => (
                <Field
                  key={name}
                  name={name}
                  spec={spec}
                  value={draft[name] ?? ''}
                  onChange={(v) => setDraft((d) => ({ ...d, [name]: v }))}
                />
              ))}
            </div>
          )}
          <DialogFooter>
            <Button variant="outline" onClick={() => setEditing(null)}>
              关闭
            </Button>
            {editable.length > 0 && (
              <Button
                data-testid="connector-config-save"
                disabled={busy === 'save'}
                onClick={() => void save()}
              >
                保存
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
