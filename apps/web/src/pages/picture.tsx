import { useEffect, useState } from 'react'
import { ChevronRight, Folder, FolderOpen, ImageIcon } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  fetchPictureImages,
  fetchPictureTree,
  pictureImageUrl,
  type PictureImage,
  type PictureTreeNode,
} from '@/lib/api'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { ScrollArea } from '@/components/ui/scroll-area'

function TreeItem({
  node,
  depth,
  selectedPath,
  onSelect,
}: {
  node: PictureTreeNode
  depth: number
  selectedPath: string | null
  onSelect: (path: string) => void
}) {
  const [open, setOpen] = useState(true)

  if (node.type === 'folder') {
    const active = selectedPath === node.path
    return (
      <div>
        <Button
          variant="ghost"
          onClick={() => {
            onSelect(node.path)
            setOpen((v) => !v)
          }}
          className={cn(
            'flex h-[34px] w-full items-center justify-start gap-1 rounded-md px-2 text-sm',
            active
              ? 'bg-primary text-primary-foreground hover:bg-primary hover:text-primary-foreground'
              : 'text-foreground'
          )}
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

  return (
    <div
      className="flex h-[34px] w-full items-center justify-start gap-2 rounded-md px-2 text-sm text-muted-foreground"
      style={{ paddingLeft: 8 + depth * 12 }}
    >
      <ImageIcon className="size-4 shrink-0" aria-hidden />
      <span className="truncate">{node.name}</span>
    </div>
  )
}

export default function PicturePage() {
  const [tree, setTree] = useState<PictureTreeNode[]>([])
  const [treeLoading, setTreeLoading] = useState(true)
  const [treeError, setTreeError] = useState<string | null>(null)

  const [selectedPath, setSelectedPath] = useState<string | null>(null)
  const [images, setImages] = useState<PictureImage[]>([])
  const [imagesLoading, setImagesLoading] = useState(false)
  const [imagesError, setImagesError] = useState<string | null>(null)

  const [preview, setPreview] = useState<PictureImage | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchPictureTree()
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
    let cancelled = false
    setImagesLoading(true)
    setImagesError(null)
    fetchPictureImages(selectedPath ?? '')
      .then((imgs) => {
        if (!cancelled) setImages(imgs)
      })
      .catch(() => {
        if (!cancelled) setImagesError('加载图片失败')
      })
      .finally(() => {
        if (!cancelled) setImagesLoading(false)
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
          <div data-testid="picture-tree" className="p-2">
            {treeLoading ? (
              <p className="px-2 py-2 text-sm text-muted-foreground">加载中…</p>
            ) : treeError ? (
              <p className="px-2 py-2 text-sm text-destructive">{treeError}</p>
            ) : tree.length === 0 ? (
              <p className="px-2 py-2 text-sm text-muted-foreground">暂无图片目录</p>
            ) : (
              tree.map((node) => (
                <TreeItem
                  key={node.path}
                  node={node}
                  depth={0}
                  selectedPath={selectedPath}
                  onSelect={setSelectedPath}
                />
              ))
            )}
          </div>
        </ScrollArea>
      </Card>

      <main className="flex min-w-0 flex-1 flex-col">
        {imagesLoading ? (
          <p className="p-6 text-sm text-muted-foreground">加载中…</p>
        ) : imagesError ? (
          <p className="p-6 text-sm text-destructive">{imagesError}</p>
        ) : images.length === 0 ? (
          <div className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground">
            暂无图片
          </div>
        ) : (
          <div
            data-testid="picture-grid"
            className="grid flex-1 auto-rows-min grid-cols-4 gap-3 overflow-auto"
          >
            {images.map((img) => (
              <Button
                key={img.path}
                variant="ghost"
                data-testid="picture-thumb"
                className="flex h-auto flex-col items-stretch gap-2 rounded-lg border border-border bg-background p-2 text-left"
                onClick={() => setPreview(img)}
              >
                <img
                  src={pictureImageUrl(img.path)}
                  alt={img.name}
                  loading="lazy"
                  className="h-32 w-full rounded-md object-cover"
                />
                <span className="truncate text-xs font-normal text-muted-foreground">
                  {img.name}
                </span>
              </Button>
            ))}
          </div>
        )}
      </main>

      <Dialog open={preview !== null} onOpenChange={(v) => !v && setPreview(null)}>
        <DialogContent className="max-w-3xl">
          <DialogHeader>
            <DialogTitle>{preview?.name}</DialogTitle>
          </DialogHeader>
          {preview && (
            <img
              data-testid="picture-preview"
              src={pictureImageUrl(preview.path)}
              alt={preview.name}
              className="max-h-[70vh] w-full rounded-md object-contain"
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
