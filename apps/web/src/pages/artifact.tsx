// 素材（原「产物」，内部标识 artifact 不变；资料空间 v1，v1.11.0）：卡片墙 + kind 过滤 + 搜索 + 重建索引。
//
// 三列（原始件 / 派生文本 / 来源）在卡片上各露一个角：
//   原始件 → sha 前 8 位 + 「下载快照」
//   派生   → 派生状态 + 「打开文章」
//   来源   → URL + 抓取时间
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Download,
  ExternalLink,
  Globe,
  Inbox,
  Package,
  RefreshCw,
  ShieldCheck,
  Upload,
} from 'lucide-react'
import {
  fetchArtifactList,
  importDocumentFile,
  importWebPage,
  importWechatArticle,
  recheckArtifact,
  reindexArtifacts,
  type ArtifactDetail,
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
import ListShell from '@/components/composed/ListShell'
import { CARD_RATIO_CLASS } from '@/components/composed/tokens'
import { cn } from '@/lib/utils'

const KINDS: { value: string; label: string }[] = [
  { value: '', label: '全部' },
  { value: 'wechat', label: '公众号' },
  { value: 'web', label: '网页' },
  { value: 'doc', label: '文档' },
  { value: 'video', label: '视频' },
]

const KIND_LABEL: Record<string, string> = {
  wechat: '公众号',
  web: '网页',
  doc: '文档',
  video: '视频',
}

// v1.12.0：来源存活状态。空串=从未检查（本地文件或刚导入还没复查）
const SOURCE_STATUS: Record<string, { label: string; variant: 'outline' | 'secondary' }> = {
  alive: { label: '来源有效', variant: 'secondary' },
  dead: { label: '来源已失联', variant: 'outline' },
  unknown: { label: '来源未知', variant: 'outline' },
  '': { label: '未检查来源', variant: 'outline' },
}

function derivedLabel(item: ArtifactDetail): string {
  const text = item.derived.find((d) => d.role === 'text')
  if (!text) return '—'
  if (text.status === 'ready') return '就绪'
  if (text.status === 'failed') return '抽取失败'
  return '排队中'
}

export default function ArtifactPage() {
  const navigate = useNavigate()
  const [items, setItems] = useState<ArtifactDetail[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [kind, setKind] = useState('')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [nonce, setNonce] = useState(0)
  // v1.12.0：导入网页/公众号 / 单卡复查
  const [importMode, setImportMode] = useState<'web' | 'wechat' | null>(null)
  const [importUrl, setImportUrl] = useState('')
  const [importError, setImportError] = useState<string | null>(null)
  const [importing, setImporting] = useState(false)
  const [rechecking, setRechecking] = useState<string | null>(null)
  // v1.13.0：文档导入（file input + 上传中）
  const fileRef = useRef<HTMLInputElement>(null)
  const [docBusy, setDocBusy] = useState(false)

  // 取数放在 effect 里用 promise 回调，不把 setState 直接写进 effect 体
  // （否则触发 react-hooks/set-state-in-effect，本仓库已容忍 38 条同类，不再加新的）。
  useEffect(() => {
    let cancelled = false
    fetchArtifactList(kind || undefined)
      .then((r) => {
        if (!cancelled) setItems(r.items)
      })
      .catch(() => {
        if (!cancelled) setError('加载素材失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [kind, nonce])

  const pickKind = (next: string) => {
    if (next === kind) return
    setLoading(true)
    setError(null)
    setKind(next)
  }

  const shown = useMemo(() => {
    const kw = search.trim().toLowerCase()
    if (!kw) return items
    return items.filter((a) =>
      `${a.title} ${a.provenance.source_uri}`.toLowerCase().includes(kw)
    )
  }, [items, search])

  const doReindex = async () => {
    setBusy(true)
    setError(null)
    setLoading(true)
    try {
      await reindexArtifacts()
    } catch {
      setError('重建索引失败')
    } finally {
      setBusy(false)
      setNonce((n) => n + 1)
    }
  }

  const submitImport = async () => {
    const url = importUrl.trim()
    if (!/^https?:\/\//i.test(url)) {
      setImportError('请填写 http/https 链接')
      return
    }
    setImporting(true)
    setImportError(null)
    try {
      const result =
        importMode === 'wechat' ? await importWechatArticle(url) : await importWebPage(url)
      setImportMode(null)
      setImportUrl('')
      setLoading(true)
      setNonce((n) => n + 1)
      if (result.status !== 'ready') {
        setError(`快照已保存，但正文抽取失败：${result.errors.join('；') || '未知原因'}`)
      }
    } catch (e) {
      setImportError(e instanceof Error ? e.message : '导入失败')
    } finally {
      setImporting(false)
    }
  }

  const isWechatImport = importMode === 'wechat'
  const importTestPrefix = isWechatImport ? 'artifact-import-wechat' : 'artifact-import'

  const doRecheck = async (id: string) => {
    setRechecking(id)
    try {
      await recheckArtifact(id)
      setNonce((n) => n + 1)
    } catch {
      setError('来源检查失败')
    } finally {
      setRechecking(null)
    }
  }

  const onPickFile = async (e: { target: HTMLInputElement }) => {
    const file = e.target.files?.[0]
    e.target.value = '' // 允许重复选同一个文件
    if (!file) return
    setDocBusy(true)
    setError(null)
    try {
      const result = await importDocumentFile(file)
      setLoading(true)
      setNonce((n) => n + 1)
      if (result.status !== 'ready') {
        setError(`原件已保存，但抽取失败：${result.errors.join('；') || '未知原因'}`)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '文档导入失败')
    } finally {
      setDocBusy(false)
    }
  }

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Input
          data-testid="artifact-search"
          placeholder="搜索标题或来源…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="h-8 w-56 text-xs"
        />
        <div className="flex flex-wrap items-center gap-1">
          {KINDS.map((k) => (
            <Button
              key={k.value || 'all'}
              size="sm"
              variant={kind === k.value ? 'secondary' : 'ghost'}
              className="h-7 px-2 text-xs"
              data-testid={`artifact-kind-${k.value || 'all'}`}
              onClick={() => pickKind(k.value)}
            >
              {k.label}
            </Button>
          ))}
        </div>
        <div className="ml-auto flex items-center gap-2">
          <span className="text-xs text-muted-foreground" data-testid="artifact-count">
            {shown.length} 个素材
          </span>
          <Button
            size="sm"
            variant="outline"
            data-testid="artifact-import-wechat"
            onClick={() => {
              setImportError(null)
              setImportMode('wechat')
            }}
          >
            <Inbox className="mr-1 size-4" aria-hidden />
            导入公众号
          </Button>
          <Button
            size="sm"
            variant="outline"
            data-testid="artifact-import-web"
            onClick={() => {
              setImportError(null)
              setImportMode('web')
            }}
          >
            <Globe className="mr-1 size-4" aria-hidden />
            导入网页
          </Button>
          <input
            ref={fileRef}
            type="file"
            accept=".pdf,.docx,.xlsx,.pptx"
            className="hidden"
            data-testid="artifact-import-file"
            onChange={(e) => void onPickFile(e)}
          />
          <Button
            size="sm"
            variant="outline"
            data-testid="artifact-import-doc"
            disabled={docBusy}
            onClick={() => fileRef.current?.click()}
          >
            <Upload className={cn('mr-1 size-4', docBusy && 'animate-bounce')} aria-hidden />
            {docBusy ? '导入中…' : '导入文档'}
          </Button>
          <Button
            size="sm"
            variant="outline"
            data-testid="artifact-reindex"
            disabled={busy}
            onClick={() => void doReindex()}
          >
            <RefreshCw className={cn('mr-1 size-4', busy && 'animate-spin')} aria-hidden />
            重建索引
          </Button>
        </div>
      </div>

      <ListShell
        loading={loading}
        error={error}
        isEmpty={shown.length === 0}
        emptyText="还没有素材：点「导入公众号 / 网页 / 文档」，或等待视频适配器接入"
        emptyTestId="artifact-empty"
        layout="grid"
        bodyTestId="artifact-grid"
        // 卡片栅格与比例统一走 tokens.ts（列数随宽度自适应）
      >
        {shown.map((a) => (
          <Card
            key={a.id}
            data-testid={`artifact-card-${a.id}`}
            className={CARD_RATIO_CLASS}
          >
            <div className="flex items-start gap-2">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-muted">
                <Package className="size-4 text-muted-foreground" aria-hidden />
              </div>
              <div className="min-w-0 flex-1">
                <div className="truncate text-sm font-medium" title={a.title}>
                  {a.title || a.id}
                </div>
                <div
                  className="truncate text-[11px] text-muted-foreground"
                  title={a.provenance.source_uri}
                >
                  {a.provenance.source_uri || '本地文件'}
                </div>
              </div>
              {/* 两个徽章竖排：把来源状态从元信息行挪上来，元信息行就能保持单行。
                  本地文件（文档）没有来源链接，就不显示「未检查来源」这种误导性的徽章。 */}
              <div className="flex shrink-0 flex-col items-end gap-1">
                <Badge variant="outline" className="px-1.5 text-[10px]">
                  {KIND_LABEL[a.kind] ?? a.kind}
                </Badge>
                {a.provenance.source_uri ? (
                  <Badge
                    variant={SOURCE_STATUS[a.provenance.status]?.variant ?? 'outline'}
                    className="px-1.5 text-[10px]"
                    data-testid={`artifact-source-${a.id}`}
                  >
                    {SOURCE_STATUS[a.provenance.status]?.label ?? '未检查来源'}
                  </Badge>
                ) : null}
              </div>
            </div>

            <div className="flex items-center gap-x-3 overflow-hidden text-[11px] whitespace-nowrap text-muted-foreground">
              <span className="truncate">抓取 {a.provenance.captured_at || '—'}</span>
              <span className="shrink-0">派生 {derivedLabel(a)}</span>
              <span className="shrink-0 font-mono">sha {a.original.sha256.slice(0, 8)}</span>
            </div>

            <div className="mt-auto flex flex-wrap items-center gap-1 pt-1">
              {a.article_path ? (
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 px-2 text-xs"
                  data-testid={`artifact-open-${a.id}`}
                  onClick={() =>
                    navigate(`/article?path=${encodeURIComponent(a.article_path)}`)
                  }
                >
                  <ExternalLink className="mr-1 size-3.5" aria-hidden />
                  打开文章
                </Button>
              ) : null}
              {a.kind === 'doc' ? (
                <>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-8 px-2 text-xs"
                    title="PDF/图片内联预览；Office 文件会下载原件"
                    data-testid={`artifact-preview-${a.id}`}
                    onClick={() =>
                      window.open(`/api/artifact/${a.id}/original`, '_blank', 'noopener')
                    }
                  >
                    <ExternalLink className="mr-1 size-3.5" aria-hidden />
                    预览
                  </Button>
                  <a
                    href={`/api/artifact/${a.id}/original?download=1`}
                    data-testid={`artifact-download-${a.id}`}
                    className="inline-flex"
                  >
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-8 px-2 text-xs"
                      title="下载原件（mime 按真实类型）"
                    >
                      <Download className="mr-1 size-3.5" aria-hidden />
                      原件
                    </Button>
                  </a>
                </>
              ) : (
                <>
                  <a
                    href={`/api/artifact/${a.id}/snapshot`}
                    data-testid={`artifact-snapshot-${a.id}`}
                    className="inline-flex"
                  >
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-8 px-2 text-xs"
                      title="下载原始快照（text/plain + attachment）"
                    >
                      <Download className="mr-1 size-3.5" aria-hidden />
                      快照
                    </Button>
                  </a>
                  {a.provenance.source_uri ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-8 px-2 text-xs"
                      title="检查来源是否还活着"
                      data-testid={`artifact-recheck-${a.id}`}
                      disabled={rechecking === a.id}
                      onClick={() => void doRecheck(a.id)}
                    >
                      <ShieldCheck className="mr-1 size-3.5" aria-hidden />
                      检查
                    </Button>
                  ) : null}
                </>
              )}
            </div>
          </Card>
        ))}
      </ListShell>

      <Dialog
        open={importMode !== null}
        onOpenChange={(open) => {
          if (!open) {
            setImportMode(null)
            setImportError(null)
          }
        }}
      >
        <DialogContent data-testid={`${importTestPrefix}-dialog`}>
          <DialogHeader>
            <DialogTitle>{isWechatImport ? '导入公众号文章' : '导入网页快照'}</DialogTitle>
          </DialogHeader>
          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">
              {isWechatImport
                ? '粘贴 mp.weixin.qq.com 链接。会先存一份快照（原始 HTML + 图片本地化），再生成可编辑的 Markdown。'
                : '粘贴 http/https 链接。会存一份原始 HTML 快照（正文转 Markdown、图片本地化）；链接以后失效，快照仍在。'}
            </p>
            <Input
              data-testid={`${importTestPrefix}-url`}
              autoFocus
              value={importUrl}
              onChange={(e) => setImportUrl(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !importing) void submitImport()
              }}
              placeholder={
                isWechatImport ? 'https://mp.weixin.qq.com/s/...' : 'https://example.com/article'
              }
            />
            {importError && (
              <p data-testid={`${importTestPrefix}-error`} className="text-xs text-destructive">
                {importError}
              </p>
            )}
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              data-testid={`${importTestPrefix}-cancel`}
              onClick={() => setImportMode(null)}
            >
              取消
            </Button>
            <Button
              data-testid={`${importTestPrefix}-confirm`}
              disabled={importing || !/^https?:\/\//i.test(importUrl.trim())}
              onClick={() => void submitImport()}
            >
              {importing ? '导入中…' : '开始导入'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}




