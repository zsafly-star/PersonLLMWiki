import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Download, FileText, FolderOpen, Sparkles } from 'lucide-react'
import { fetchSkills, importSkillByUrl, type SkillItem } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import ListShell from '@/components/composed/ListShell'
import { CARD_RATIO_CLASS } from '@/components/composed/tokens'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

type Filter = 'all' | 'installed' | 'available'

function formatUpdatedAt(value: string): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

// v1.9.0 P2b：Skill 做成 Hub 形态——一张卡片一个技能，状态区分已安装/未安装。
export default function SkillPage() {
  const [items, setItems] = useState<SkillItem[]>([])
  const [roots, setRoots] = useState<{ path: string; label: string; installed: boolean }[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [filter, setFilter] = useState<Filter>('all')
  const [search, setSearch] = useState('')
  const [importOpen, setImportOpen] = useState(false)
  const [importUrl, setImportUrl] = useState('')
  const [importing, setImporting] = useState(false)
  const [importError, setImportError] = useState<string | null>(null)
  const [importSuccess, setImportSuccess] = useState<string | null>(null)

  const refreshSkills = useCallback(async () => {
    const r = await fetchSkills()
    setItems(r.items ?? [])
    setRoots(r.roots ?? [])
  }, [])

  useEffect(() => {
    let cancelled = false
    fetchSkills()
      .then((r) => {
        if (cancelled) return
        setItems(r.items ?? [])
        setRoots(r.roots ?? [])
      })
      .catch(() => {
        if (!cancelled) setError('加载技能清单失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  async function handleImport(e: FormEvent) {
    e.preventDefault()
    const url = importUrl.trim()
    if (!url) {
      setImportError('请输入技能链接')
      return
    }
    setImporting(true)
    setImportError(null)
    setImportSuccess(null)
    try {
      const result = await importSkillByUrl(url)
      await refreshSkills()
      setImportOpen(false)
      setImportUrl('')
      setImportSuccess(`已导入技能：${result.name}`)
    } catch (err) {
      setImportError(err instanceof Error ? err.message : '导入失败')
    } finally {
      setImporting(false)
    }
  }

  const shown = useMemo(() => {
    const kw = search.trim().toLowerCase()
    return items.filter((s) => {
      if (filter === 'installed' && !s.installed) return false
      if (filter === 'available' && s.installed) return false
      if (!kw) return true
      return [
        s.name,
        s.description,
        s.when_to_use,
        s.category,
        s.author,
        s.license,
        ...(s.tags ?? []),
        ...(s.allowed_tools ?? []),
      ]
        .join('\n')
        .toLowerCase()
        .includes(kw)
    })
  }, [items, filter, search])

  const installed = items.filter((s) => s.installed).length

  return (
    <div data-testid="skill-page" className="flex h-full w-full flex-col gap-3 p-4">
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2">
          <Sparkles className="size-5 text-muted-foreground" aria-hidden />
          <h1 className="text-xl font-semibold">Skill</h1>
          <Badge variant="secondary" data-testid="skill-count-installed">
            已安装 {installed}
          </Badge>
          <Badge variant="outline" data-testid="skill-count-available">
            未安装 {items.length - installed}
          </Badge>
        </div>
        <div className="ml-auto flex items-center gap-2">
          <Input
            data-testid="skill-search"
            placeholder="搜索技能…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="h-8 w-52 text-xs"
          />
          <Button
            size="sm"
            variant="outline"
            className="h-8 px-2 text-xs"
            data-testid="skill-import-open"
            onClick={() => {
              setImportError(null)
              setImportOpen(true)
            }}
          >
            <Download className="size-3.5" aria-hidden />
            导入
          </Button>
        </div>
      </div>

      {importSuccess && (
        <p className="text-xs text-emerald-600" data-testid="skill-import-success">
          {importSuccess}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-1">
        {(
          [
            ['all', '全部'],
            ['installed', '已安装'],
            ['available', '未安装'],
          ] as [Filter, string][]
        ).map(([value, label]) => (
          <Button
            key={value}
            size="sm"
            variant={filter === value ? 'secondary' : 'ghost'}
            className="h-6 px-2 text-[11px]"
            data-testid={`skill-filter-${value}`}
            onClick={() => setFilter(value)}
          >
            {label}
          </Button>
        ))}
        <span className="ml-2 text-[11px] text-muted-foreground">
          扫描根：{roots.map((r) => r.label).join(' · ') || '—'}
        </span>
      </div>

      <ListShell
        loading={loading}
        error={error}
        isEmpty={shown.length === 0}
        emptyText="没有匹配的技能"
        layout="grid"
        bodyTestId="skill-grid"
      >
        {shown.map((s) => (
          <Card
            key={s.name}
            data-testid={`skill-card-${s.name}`}
            className={cn(
              // 与产物页同一套卡片比例（tokens.ts）
              CARD_RATIO_CLASS,
              'transition-colors hover:bg-accent/40',
              (!s.installed || !s.enabled) && 'border-dashed',
              !s.enabled && 'opacity-75'
            )}
          >
            <div className="flex items-start gap-2.5">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted">
                {s.path.endsWith('SKILL.md') ? (
                  <FolderOpen className="size-4 text-muted-foreground" aria-hidden />
                ) : (
                  <FileText className="size-4 text-muted-foreground" aria-hidden />
                )}
              </div>
              <div className="min-w-0 flex-1">
                <div className="flex items-start gap-2">
                  <p className="min-w-0 flex-1 truncate text-sm font-semibold leading-5" title={s.name}>
                    {s.name}
                  </p>
                  <Badge
                    variant={s.enabled && s.installed ? 'secondary' : 'outline'}
                    className={cn(
                      'shrink-0 rounded-full px-2 py-0 text-[10px] font-medium',
                      !s.enabled && 'border-muted-foreground/40 text-muted-foreground',
                      s.enabled && !s.installed && 'border-amber-500/50 text-amber-700'
                    )}
                    data-testid={`skill-status-${s.name}`}
                  >
                    {!s.enabled ? '已停用' : s.installed ? '已安装' : '未安装'}
                  </Badge>
                </div>
                <div
                  className="mt-1.5 flex flex-wrap items-center gap-1.5"
                  data-testid={`skill-meta-${s.name}`}
                >
                  <Badge
                    variant="outline"
                    className="max-w-full truncate rounded-full px-2 py-0 text-[10px] font-normal text-muted-foreground"
                    title={`来源：${s.root_label}`}
                  >
                    {s.root_label}
                  </Badge>
                  <Badge
                    variant="secondary"
                    className="rounded-full px-2 py-0 font-mono text-[10px] font-normal"
                    title="版本"
                    data-testid={`skill-version-${s.name}`}
                  >
                    v{s.version}
                  </Badge>
                  <Badge
                    variant="outline"
                    className="rounded-full px-2 py-0 text-[10px] font-normal text-muted-foreground"
                    title="最后更新日期"
                    data-testid={`skill-updated-${s.name}`}
                  >
                    更新于 {formatUpdatedAt(s.updated_at)}
                  </Badge>
                </div>
                {(s.category ||
                  s.author ||
                  s.license ||
                  (s.tags ?? []).length > 0 ||
                  (s.allowed_tools ?? []).length > 0) && (
                  <div
                    className="mt-1 flex flex-wrap items-center gap-1"
                    data-testid={`skill-extra-${s.name}`}
                  >
                    {s.category && (
                      <Badge
                        variant="secondary"
                        className="rounded-full px-2 py-0 text-[10px] font-normal"
                        title="分类"
                        data-testid={`skill-category-${s.name}`}
                      >
                        {s.category}
                      </Badge>
                    )}
                    {(s.tags ?? []).slice(0, 3).map((tag) => (
                      <Badge
                        key={tag}
                        variant="outline"
                        className="rounded-full px-2 py-0 text-[10px] font-normal text-muted-foreground"
                        title={`标签：${tag}`}
                      >
                        #{tag}
                      </Badge>
                    ))}
                    {(s.tags ?? []).length > 3 && (
                      <Badge
                        variant="outline"
                        className="rounded-full px-2 py-0 text-[10px] font-normal text-muted-foreground"
                        title={(s.tags ?? []).slice(3).join('、')}
                      >
                        +{(s.tags ?? []).length - 3}
                      </Badge>
                    )}
                    {s.author && (
                      <Badge
                        variant="outline"
                        className="max-w-full truncate rounded-full px-2 py-0 text-[10px] font-normal text-muted-foreground"
                        title={`作者/维护者：${s.author}`}
                        data-testid={`skill-author-${s.name}`}
                      >
                        @{s.author}
                      </Badge>
                    )}
                    {s.license && (
                      <Badge
                        variant="outline"
                        className="rounded-full px-2 py-0 text-[10px] font-normal text-muted-foreground"
                        title={`许可证：${s.license}`}
                        data-testid={`skill-license-${s.name}`}
                      >
                        {s.license}
                      </Badge>
                    )}
                    {(s.allowed_tools ?? []).length > 0 && (
                      <Badge
                        variant="outline"
                        className="rounded-full px-2 py-0 text-[10px] font-normal text-muted-foreground"
                        title={`允许工具：${(s.allowed_tools ?? []).join('、')}`}
                        data-testid={`skill-tools-${s.name}`}
                      >
                        工具 {(s.allowed_tools ?? []).length}
                      </Badge>
                    )}
                  </div>
                )}
              </div>
            </div>

            <div className="relative min-h-0 flex-1 overflow-hidden" title={s.description}>
              <p className="break-words text-xs leading-5 text-muted-foreground">
                {s.description || '（无描述）'}
              </p>
              <div
                aria-hidden
                className="pointer-events-none absolute inset-x-0 bottom-0 h-4 bg-gradient-to-t from-card to-transparent"
              />
            </div>

            {s.when_to_use && (
              <div className="flex min-w-0 items-center gap-1.5">
                <Badge
                  variant="outline"
                  className="shrink-0 rounded-full px-1.5 py-0 text-[10px] font-normal text-muted-foreground"
                >
                  何时用
                </Badge>
                <p
                  className="min-w-0 flex-1 truncate text-[11px] text-muted-foreground/80"
                  title={s.when_to_use}
                >
                  {s.when_to_use}
                </p>
              </div>
            )}

            <p className="truncate font-mono text-[10px] text-muted-foreground/60" title={s.path}>
              {s.path}
            </p>
          </Card>
        ))}
      </ListShell>

      <p className="text-[11px] text-muted-foreground">
        已安装 = 落在项目 / 用户 / 共享扫描根；未安装 = 只在随包 seed 里，尚未装进扫描根。可通过右上角「导入」安装链接里的技能。
      </p>

      <Dialog
        open={importOpen}
        onOpenChange={(open) => {
          if (importing) return
          setImportOpen(open)
          if (!open) {
            setImportError(null)
          }
        }}
      >
        <DialogContent className="max-w-lg" data-testid="skill-import-dialog">
          <DialogHeader>
            <DialogTitle>导入技能</DialogTitle>
            <DialogDescription>
              粘贴 SkillHub 技能页链接，或 zip / tar.gz / SKILL.md 直链，PLW 会自动下载并加载到全局共享技能。
            </DialogDescription>
          </DialogHeader>
          <form className="flex flex-col gap-3" onSubmit={handleImport}>
            <Input
              data-testid="skill-import-url"
              placeholder="https://skillhub.cn/skills/..."
              value={importUrl}
              onChange={(e) => {
                setImportUrl(e.target.value)
                if (importError) setImportError(null)
              }}
              disabled={importing}
              autoFocus
            />
            {importError && (
              <p className="text-xs text-destructive" data-testid="skill-import-error">
                {importError}
              </p>
            )}
            <p className="text-[11px] text-muted-foreground">
              导入后立即对 DSH、WorkBuddy 等接入 PLW MCP 的智能体生效；同名技能不会覆盖。
            </p>
            <DialogFooter>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                onClick={() => setImportOpen(false)}
                disabled={importing}
              >
                取消
              </Button>
              <Button
                type="submit"
                size="sm"
                data-testid="skill-import-submit"
                disabled={importing || !importUrl.trim()}
              >
                {importing ? '下载中…' : '下载并导入'}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  )
}
