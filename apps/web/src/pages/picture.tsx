import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  CheckSquare,
  FolderPlus,
  Square,
  Trash2,
  Upload,
} from 'lucide-react'
import {
  createPictureFolder,
  deletePictureFolder,
  deletePictureImages,
  fetchPictureImages,
  fetchPictureTree,
  pictureImageUrl,
  uploadPictureImages,
  type PictureImage,
  type PictureTreeNode,
} from '@/lib/api'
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
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import SidePanel from '@/components/composed/SidePanel'
import FileTree from '@/components/composed/FileTree'
import { SplitMain, SplitView } from '@/components/composed/SplitView'

export default function PicturePage() {
  const [tree, setTree] = useState<PictureTreeNode[]>([])
  const [treeLoading, setTreeLoading] = useState(true)
  const [treeError, setTreeError] = useState<string | null>(null)
  const [openMap, setOpenMap] = useState<Record<string, boolean>>({})

  const [selectedPath, setSelectedPath] = useState<string | null>(null)
  const [images, setImages] = useState<PictureImage[]>([])
  const [imagesLoading, setImagesLoading] = useState(true)
  const [imagesError, setImagesError] = useState<string | null>(null)

  const [preview, setPreview] = useState<PictureImage | null>(null)
  const [checked, setChecked] = useState<Set<string>>(new Set())
  const [filter, setFilter] = useState('')

  const [folderDialogOpen, setFolderDialogOpen] = useState(false)
  const [newFolderName, setNewFolderName] = useState('')
  const [deleteFolderOpen, setDeleteFolderOpen] = useState(false)
  const [deleteImagesOpen, setDeleteImagesOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const reloadTree = useCallback(async () => {
    const t = await fetchPictureTree()
    setTree(t)
    return t
  }, [])

  const reloadImages = useCallback(async (path: string | null) => {
    const imgs = await fetchPictureImages(path ?? '')
    setImages(imgs)
    setChecked(new Set())
    return imgs
  }, [])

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

  // 切换目录时在事件里重置加载态，避免 effect 内同步 setState 触发额外渲染
  const selectFolder = (path: string | null) => {
    setImagesLoading(true)
    setImagesError(null)
    setSelectedPath(path)
  }

  useEffect(() => {
    let cancelled = false
    fetchPictureImages(selectedPath ?? '')
      .then((imgs) => {
        if (!cancelled) {
          setImages(imgs)
          setChecked(new Set())
        }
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

  const shownImages = useMemo(() => {
    const kw = filter.trim().toLowerCase()
    if (!kw) return images
    return images.filter((i) => i.name.toLowerCase().includes(kw))
  }, [filter, images])

  const currentFolderName = useMemo(() => {
    if (!selectedPath) return '全部图片'
    const idx = Math.max(selectedPath.lastIndexOf('\\'), selectedPath.lastIndexOf('/'))
    return idx >= 0 ? selectedPath.slice(idx + 1) : selectedPath
  }, [selectedPath])

  const runAction = async (fn: () => Promise<void>) => {
    setBusy(true)
    setActionError(null)
    try {
      await fn()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : '操作失败')
    } finally {
      setBusy(false)
    }
  }

  const toggleCheck = (path: string) => {
    setChecked((prev) => {
      const next = new Set(prev)
      if (next.has(path)) next.delete(path)
      else next.add(path)
      return next
    })
  }

  const handleUpload = (files: FileList | null) =>
    runAction(async () => {
      if (!files || files.length === 0) return
      await uploadPictureImages(selectedPath ?? '', Array.from(files))
      await Promise.all([reloadTree(), reloadImages(selectedPath)])
      if (fileInputRef.current) fileInputRef.current.value = ''
    })

  const submitNewFolder = () =>
    runAction(async () => {
      const name = newFolderName.trim()
      if (!name) {
        setActionError('文件夹名不能为空')
        return
      }
      await createPictureFolder(selectedPath ?? '', name)
      await reloadTree()
      setOpenMap((prev) => ({ ...prev, ...(selectedPath ? { [selectedPath]: true } : {}) }))
      setFolderDialogOpen(false)
      setNewFolderName('')
    })

  const submitDeleteFolder = () =>
    runAction(async () => {
      if (!selectedPath) return
      await deletePictureFolder(selectedPath)
      selectFolder(null)
      await Promise.all([reloadTree(), reloadImages(null)])
      setDeleteFolderOpen(false)
    })

  const submitDeleteImages = () =>
    runAction(async () => {
      const paths = Array.from(checked)
      if (paths.length === 0) return
      await deletePictureImages(paths)
      await Promise.all([reloadTree(), reloadImages(selectedPath)])
      setDeleteImagesOpen(false)
    })

  return (
    <SplitView>
      <SidePanel
        title="目录"
        bodyTestId="picture-tree"
        actions={
          <Button
            variant="ghost"
            size="icon"
            className="size-7"
            data-testid="picture-new-folder"
            aria-label="新建文件夹"
            title="新建文件夹"
            disabled={busy}
            onClick={() => {
              setNewFolderName('')
              setFolderDialogOpen(true)
            }}
          >
            <FolderPlus className="size-4" />
          </Button>
        }
        footer={
          actionError ? (
            <p
              data-testid="picture-action-error"
              className="border-t border-border px-3 py-2 text-xs text-destructive"
            >
              {actionError}
            </p>
          ) : null
        }
      >
        {treeLoading ? (
          <p className="px-2 py-2 text-sm text-muted-foreground">加载中…</p>
        ) : treeError ? (
          <p className="px-2 py-2 text-sm text-destructive">{treeError}</p>
        ) : tree.length === 0 ? (
          <p className="px-2 py-2 text-sm text-muted-foreground">暂无图片目录</p>
        ) : (
          <FileTree
            nodes={tree}
            selectedPath={selectedPath}
            openMap={openMap}
            onToggle={(p) => setOpenMap((prev) => ({ ...prev, [p]: !(prev[p] ?? true) }))}
            onSelect={selectFolder}
            showFiles={false}
            rowTestId={(node) => `picture-folder-${node.name}`}
          />
        )}
      </SidePanel>

      <SplitMain>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <h1 data-testid="picture-folder-title" className="mr-1 text-xl font-semibold">
            {currentFolderName}
          </h1>
          <span className="text-xs text-muted-foreground">
            {shownImages.length} 张（含子目录）
          </span>

          <div className="ml-auto flex items-center gap-1">
            <Input
              data-testid="picture-search"
              placeholder="搜索图片…"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              className="h-8 w-40 text-xs"
            />
            <input
              ref={fileInputRef}
              data-testid="picture-upload-input"
              type="file"
              accept="image/*"
              multiple
              className="hidden"
              onChange={(e) => handleUpload(e.target.files)}
            />
            <Button
              size="sm"
              variant="outline"
              data-testid="picture-upload"
              disabled={busy}
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload className="mr-1 size-4" />
              上传
            </Button>
            <Button
              size="sm"
              variant="outline"
              data-testid="picture-new-subfolder"
              disabled={busy}
              onClick={() => {
                setNewFolderName('')
                setFolderDialogOpen(true)
              }}
            >
              <FolderPlus className="mr-1 size-4" />
              新建文件夹
            </Button>
            <Button
              size="sm"
              variant="outline"
              data-testid="picture-delete-folder"
              className="text-destructive"
              disabled={busy || !selectedPath}
              onClick={() => setDeleteFolderOpen(true)}
            >
              <Trash2 className="mr-1 size-4" />
              删除文件夹
            </Button>
          </div>
        </div>

        {checked.size > 0 && (
          <div className="mb-3 flex items-center gap-2 rounded-md border border-border bg-muted/40 px-3 py-2">
            <span data-testid="picture-checked-count" className="text-sm">
              已选 {checked.size} 张
            </span>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setChecked(new Set())}
              data-testid="picture-clear-selection"
            >
              取消选择
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="ml-auto text-destructive"
              data-testid="picture-delete-selected"
              disabled={busy}
              onClick={() => setDeleteImagesOpen(true)}
            >
              <Trash2 className="mr-1 size-4" />
              删除选中
            </Button>
          </div>
        )}

        {imagesLoading ? (
          <p className="p-6 text-sm text-muted-foreground">加载中…</p>
        ) : imagesError ? (
          <p className="p-6 text-sm text-destructive">{imagesError}</p>
        ) : shownImages.length === 0 ? (
          <div className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground">
            {images.length === 0 ? '暂无图片，点右上角「上传」' : '没有匹配的图片'}
          </div>
        ) : (
          <div
            data-testid="picture-grid"
            className="grid flex-1 auto-rows-min grid-cols-4 gap-3 overflow-auto"
          >
            {shownImages.map((img) => (
              <div
                key={img.path}
                className="relative rounded-lg border border-border bg-background p-2"
              >
                <Button
                  variant="ghost"
                  size="icon"
                  data-testid="picture-check"
                  aria-label={checked.has(img.path) ? '取消选择' : '选择'}
                  aria-pressed={checked.has(img.path)}
                  className="absolute right-3 top-3 z-10 size-6 bg-background/80"
                  onClick={() => toggleCheck(img.path)}
                >
                  {checked.has(img.path) ? (
                    <CheckSquare className="size-4 text-primary" />
                  ) : (
                    <Square className="size-4 text-muted-foreground" />
                  )}
                </Button>
                <Button
                  variant="ghost"
                  data-testid="picture-thumb"
                  className="flex h-auto w-full flex-col items-stretch gap-2 p-0 text-left"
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
                  {img.folder && (
                    <span className="truncate text-[10px] text-muted-foreground/60">
                      {img.folder}
                    </span>
                  )}
                </Button>
              </div>
            ))}
          </div>
        )}
      </SplitMain>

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

      <Dialog open={folderDialogOpen} onOpenChange={setFolderDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>新建文件夹</DialogTitle>
          </DialogHeader>
          <Input
            data-testid="picture-folder-input"
            autoFocus
            value={newFolderName}
            onChange={(e) => setNewFolderName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') submitNewFolder()
            }}
            placeholder="文件夹名称"
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setFolderDialogOpen(false)}>
              取消
            </Button>
            <Button data-testid="picture-folder-confirm" disabled={busy} onClick={submitNewFolder}>
              确定
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog open={deleteFolderOpen} onOpenChange={setDeleteFolderOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除文件夹</AlertDialogTitle>
            <AlertDialogDescription>
              「{currentFolderName}」及其下所有图片会被删除，不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction data-testid="picture-delete-folder-confirm" onClick={submitDeleteFolder}>
              删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={deleteImagesOpen} onOpenChange={setDeleteImagesOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除图片</AlertDialogTitle>
            <AlertDialogDescription>
              已选 {checked.size} 张图片会被删除，不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              data-testid="picture-delete-images-confirm"
              onClick={submitDeleteImages}
            >
              删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SplitView>
  )
}
