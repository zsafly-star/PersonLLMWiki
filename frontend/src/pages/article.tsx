import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { ChevronRight, FileText, Folder, FolderOpen } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  fetchArticleContent,
  fetchArticleTree,
  type ArticleContent,
  type ArticleTreeNode,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'

function stripMd(name: string): string {
  return name.replace(/\.md$/, '')
}

function TreeItem({
  node,
  depth,
  selectedPath,
  onSelect,
}: {
  node: ArticleTreeNode
  depth: number
  selectedPath: string | null
  onSelect: (path: string) => void
}) {
  const [open, setOpen] = useState(true)

  if (node.type === 'folder') {
    return (
      <div>
        <Button
          variant="ghost"
          onClick={() => setOpen((v) => !v)}
          className="flex h-[34px] w-full items-center justify-start gap-1 rounded-md px-2 text-sm text-foreground"
          style={{ paddingLeft: 8 + depth * 12 }}
        >
          <ChevronRight
            className={cn('size-3 shrink-0 transition-transform', open && 'rotate-90')}
            aria-hidden
          />
          {open ? (
            <FolderOpen className="size-4 shrink-0" aria-hidden />
          ) : (
            <Folder className="size-4 shrink-0" aria-hidden />
          )}
          <span className="truncate">{node.name}</span>
        </Button>
        {open &&
          node.children?.map((child) => (
            <TreeItem
              key={child.path}
              node={child}
              depth={depth + 1}
              selectedPath={selectedPath}
              onSelect={onSelect}
            />
          ))}
      </div>
    )
  }

  const active = selectedPath === node.path
  return (
    <Button
      variant="ghost"
      onClick={() => onSelect(node.path)}
      className={cn(
        'flex h-[34px] w-full items-center justify-start gap-2 rounded-md px-2 text-sm',
        active
          ? 'bg-primary text-primary-foreground hover:bg-primary hover:text-primary-foreground'
          : 'text-foreground'
      )}
      style={{ paddingLeft: 8 + depth * 12 }}
    >
      <FileText className="size-4 shrink-0" aria-hidden />
      <span className="truncate">{stripMd(node.name)}</span>
    </Button>
  )
}

export default function ArticlePage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const selectedPath = searchParams.get('path')

  const [tree, setTree] = useState<ArticleTreeNode[]>([])
  const [treeLoading, setTreeLoading] = useState(true)
  const [treeError, setTreeError] = useState<string | null>(null)

  const [content, setContent] = useState<ArticleContent | null>(null)
  const [contentLoading, setContentLoading] = useState(false)
  const [contentError, setContentError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchArticleTree()
      .then((t) => {
        if (!cancelled) setTree(t)
      })
      .catch(() => {
        if (!cancelled) setTreeError('加载目录失败')
      })
      .finally(() => {
        if (!cancelled) setTreeLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    if (!selectedPath) {
      setContent(null)
      setContentError(null)
      return
    }
    let cancelled = false
    setContentLoading(true)
    setContentError(null)
    fetchArticleContent(selectedPath)
      .then((c) => {
        if (!cancelled) setContent(c)
      })
      .catch(() => {
        if (!cancelled) setContentError('加载文章失败')
      })
      .finally(() => {
        if (!cancelled) setContentLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [selectedPath])

  return (
    <div className="flex h-full w-full gap-4 p-4">
      <Card className="flex w-64 shrink-0 flex-col overflow-hidden">
        <div className="border-b border-border px-3 py-2 text-sm font-medium">目录</div>
        <ScrollArea className="flex-1">
          <div className="p-2">
            {treeLoading ? (
              <p className="px-2 py-2 text-sm text-muted-foreground">加载中…</p>
            ) : treeError ? (
              <p className="px-2 py-2 text-sm text-destructive">{treeError}</p>
            ) : tree.length === 0 ? (
              <p
                data-testid="article-empty"
                className="px-2 py-2 text-sm text-muted-foreground"
              >
                暂无文章
              </p>
            ) : (
              tree.map((node) => (
                <TreeItem
                  key={node.path}
                  node={node}
                  depth={0}
                  selectedPath={selectedPath}
                  onSelect={(path) => setSearchParams({ path })}
                />
              ))
            )}
          </div>
        </ScrollArea>
      </Card>

      <main className="flex flex-1 flex-col overflow-hidden">
        {selectedPath ? (
          contentLoading ? (
            <p className="p-6 text-sm text-muted-foreground">加载中…</p>
          ) : contentError ? (
            <p className="p-6 text-sm text-destructive">{contentError}</p>
          ) : content ? (
            <Card className="flex flex-1 flex-col overflow-hidden">
              <div className="flex items-center gap-2 border-b border-border px-6 py-3">
                <h1 data-testid="article-title" className="text-lg font-semibold">
                  {content.title}
                </h1>
                <Badge variant="secondary">文章</Badge>
              </div>
              <ScrollArea className="flex-1">
                <article
                  data-testid="article-prose"
                  className="prose prose-neutral max-w-none p-6"
                >
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>
                    {content.raw}
                  </ReactMarkdown>
                </article>
              </ScrollArea>
            </Card>
          ) : null
        ) : (
          <div className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground">
            请在左侧选择一篇文章
          </div>
        )}
      </main>
    </div>
  )
}
