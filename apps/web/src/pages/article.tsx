import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  Eye,
  FileText,
  Folder,
  FolderPlus,
  Pencil,
  Plus,
  Save,
  Trash2,
  X,
} from 'lucide-react'
import {
  createArticleDocument,
  createArticleFolder,
  deleteArticleNode,
  fetchArticleContent,
  fetchArticleTree,
  fetchPath,
  moveArticleNode,
  renameArticleNode,
  renderArticlePreview,
  saveArticleContent,
  saveArticleSortOrder,
  type ArticleContent,
  type ArticleTreeNode,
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
import { ScrollArea } from '@/components/ui/scroll-area'
import SidePanel from '@/components/composed/SidePanel'
import { SplitMain, SplitView } from '@/components/composed/SplitView'
import ListRow from '@/components/composed/ListRow'
import FileTree from '@/components/composed/FileTree'
import MarkdownEditor from '@/components/MarkdownEditor'

function stripMd(name: string): string {
  return name.replace(/\.md$/, '')
}

function isWindowsPath(p: string): boolean {
  return p.includes('\\')
}

function joinPath(parent: string, child: string): string {
  const sep = isWindowsPath(parent) ? '\\' : '/'
  return parent.replace(/[\\/]+$/, '') + sep + child
}

function parentOf(path: string): string {
  const idx = Math.max(path.lastIndexOf('\\'), path.lastIndexOf('/'))
  return idx > 0 ? path.slice(0, idx) : path
}

function findNode(nodes: ArticleTreeNode[], path: string): ArticleTreeNode | null {
  for (const node of nodes) {
    if (node.path === path) return node
    if (node.children) {
      const hit = findNode(node.children, path)
      if (hit) return hit
    }
  }
  return null
}

/** 与后端 build_file_tree 的 os.path.splitext(x)[0] 对齐：排序落库用「去掉扩展名」的名字 */
function sortKeyOf(name: string): string {
  return name.replace(/\.[^./\\]+$/, '')
}

/** 在本地树里先按给定顺序重排某父目录的子项（拖拽后的即时反馈） */
function reorderSiblings(
  nodes: ArticleTreeNode[],
  parentPath: string,
  orderedPaths: string[]
): ArticleTreeNode[] {
  const rank = new Map(orderedPaths.map((p, i) => [p, i]))
  const sortList = (list: ArticleTreeNode[]) =>
    [...list].sort(
      (a, b) =>
        (rank.get(a.path) ?? Number.MAX_SAFE_INTEGER) -
        (rank.get(b.path) ?? Number.MAX_SAFE_INTEGER)
    )
  if (nodes.length > 0 && parentOf(nodes[0].path) === parentPath) return sortList(nodes)
  return nodes.map((n) => {
    if (n.path === parentPath) return { ...n, children: sortList(n.children ?? []) }
    if (n.children) {
      return { ...n, children: reorderSiblings(n.children, parentPath, orderedPaths) }
    }
    return n
  })
}

/** 取某父目录（含树根目录）当前的子项列表 */
function siblingChildren(
  nodes: ArticleTreeNode[],
  parentPath: string
): ArticleTreeNode[] {
  if (nodes.length > 0 && parentOf(nodes[0].path) === parentPath) return nodes
  for (const n of nodes) {
    if (n.path === parentPath) return n.children ?? []
    if (n.children) {
      const hit = siblingChildren(n.children, parentPath)
      if (hit.length > 0) return hit
    }
  }
  return []
}

type NameDialogState = {
  mode: 'new-folder' | 'rename'
  targetPath: string
  value: string
} | null

export default function ArticlePage() {
  const [searchParams, setSearchParams] = useSearchParams()
  const selectedPath = searchParams.get('path')

  const [tree, setTree] = useState<ArticleTreeNode[]>([])
  const [treeLoading, setTreeLoading] = useState(true)
  const [treeError, setTreeError] = useState<string | null>(null)
  const [openMap, setOpenMap] = useState<Record<string, boolean>>({})
  const [filter, setFilter] = useState('')
  const [rootPath, setRootPath] = useState<string | null>(null)

  const [content, setContent] = useState<ArticleContent | null>(null)
  const [contentLoading, setContentLoading] = useState(false)
  const [contentError, setContentError] = useState<string | null>(null)

  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState('')
  const [previewHtml, setPreviewHtml] = useState<string | null>(null)
  // v1.10.0 R8/R9：未保存切换确认 + 保存前冲突确认
  const [pendingSwitch, setPendingSwitch] = useState<{ path: string | null } | null>(null)
  const [conflictOpen, setConflictOpen] = useState(false)

  const dirty = editing && content !== null && draft !== content.raw

  const [nameDialog, setNameDialog] = useState<NameDialogState>(null)
  const [deleteTarget, setDeleteTarget] = useState<ArticleTreeNode | null>(null)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)

  const reloadTree = useCallback(async () => {
    const t = await fetchArticleTree()
    setTree(t)
    return t
  }, [])

  const reloadContent = useCallback(async (path: string) => {
    const c = await fetchArticleContent(path)
    setContent(c)
    return c
  }, [])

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
    // 文章根目录：用于在"未选中任何节点"时新建
    fetchPath()
      .then((p) => {
        if (!cancelled && p.resource_path) {
          setRootPath(joinPath(p.resource_path, 'article'))
        }
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    if (!selectedPath) {
      setContent(null)
      setContentError(null)
      setEditing(false)
      return
    }
    let cancelled = false
    setContentLoading(true)
    setContentError(null)
    setEditing(false)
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

  const selectedNode = useMemo(
    () => (selectedPath ? findNode(tree, selectedPath) : null),
    [tree, selectedPath]
  )

  // 新建时的落点：选中文件夹 → 它自己；选中文件 → 它的父目录；未选中 → 文章根
  const targetFolder = useMemo(() => {
    if (selectedNode?.type === 'folder') return selectedNode.path
    if (selectedPath) return parentOf(selectedPath)
    return rootPath
  }, [selectedNode, selectedPath, rootPath])

  const toggleFolder = (path: string) => {
    setOpenMap((prev) => ({ ...prev, [path]: !(prev[path] ?? true) }))
  }

  const applyPath = (path: string | null) => {
    if (path) setSearchParams({ path })
    else setSearchParams({})
  }

  // v1.10.0 R8：有未保存修改时先问一句，不然草稿静默丢失
  const selectPath = (path: string | null) => {
    if (dirty && path !== selectedPath) {
      setPendingSwitch({ path })
      return
    }
    applyPath(path)
  }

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

  const handleCreateDocument = () =>
    runAction(async () => {
      if (!targetFolder) {
        setActionError('还没有文章根目录，先在设置里确认资源路径')
        return
      }
      const created = await createArticleDocument(targetFolder)
      await reloadTree()
      selectPath(created.path)
    })

  const handleCreateFolder = () => {
    if (!targetFolder) {
      setActionError('还没有文章根目录，先在设置里确认资源路径')
      return
    }
    setNameDialog({ mode: 'new-folder', targetPath: targetFolder, value: '' })
  }

  const handleRename = () => {
    if (!selectedPath || !selectedNode) return
    setNameDialog({
      mode: 'rename',
      targetPath: selectedPath,
      value:
        selectedNode.type === 'file' ? stripMd(selectedNode.name) : selectedNode.name,
    })
  }

  const submitNameDialog = () =>
    runAction(async () => {
      if (!nameDialog) return
      const name = nameDialog.value.trim()
      if (!name) {
        setActionError('名称不能为空')
        return
      }
      if (nameDialog.mode === 'new-folder') {
        const created = await createArticleFolder(nameDialog.targetPath, name)
        await reloadTree()
        setOpenMap((prev) => ({ ...prev, [nameDialog.targetPath]: true, [created.path]: true }))
      } else {
        const renamed = await renameArticleNode(nameDialog.targetPath, name)
        await reloadTree()
        if (renamed.path && renamed.path !== nameDialog.targetPath) {
          selectPath(renamed.path)
        } else {
          await reloadContent(nameDialog.targetPath)
        }
      }
      setNameDialog(null)
    })

  const submitDelete = () =>
    runAction(async () => {
      if (!deleteTarget) return
      await deleteArticleNode(deleteTarget.path)
      await reloadTree()
      if (selectedPath === deleteTarget.path) selectPath(null)
      setDeleteTarget(null)
    })

  // 拖拽同级换序：本地先重排，再按当前完整顺序落库（含文件夹与文件）
  const handleReorderNodes = (parentPath: string, orderedPaths: string[]) =>
    runAction(async () => {
      const names = orderedPaths.map((p) => {
        const node = findNode(tree, p)
        const base = node ? node.name : (p.split(/[\\/]/).pop() ?? p)
        return sortKeyOf(base)
      })
      setTree((prev) => reorderSiblings(prev, parentPath, orderedPaths))
      await saveArticleSortOrder(parentPath, names)
      await reloadTree()
    })

  // 文件拖到别的文件夹：先移动文件，再分别保存目标夹与源夹的顺序
  const handleMoveFile = (srcPath: string, targetFolder: string, orderedPaths: string[]) =>
    runAction(async () => {
      const srcNode = findNode(tree, srcPath)
      if (!srcNode || srcNode.type !== 'file') return
      const srcParent = parentOf(srcPath)

      const moved = await moveArticleNode(srcPath, targetFolder)

      const targetNames = orderedPaths.map((p) => {
        if (p === srcPath) {
          return sortKeyOf(moved.path.split(/[\\/]/).pop() ?? moved.path)
        }
        const node = findNode(tree, p)
        const base = node ? node.name : (p.split(/[\\/]/).pop() ?? p)
        return sortKeyOf(base)
      })
      const srcNames = siblingChildren(tree, srcParent)
        .filter((n) => n.path !== srcPath)
        .map((n) => sortKeyOf(n.name))

      await Promise.all([
        saveArticleSortOrder(targetFolder, targetNames),
        saveArticleSortOrder(srcParent, srcNames),
      ])

      setOpenMap((prev) => ({ ...prev, [targetFolder]: true }))
      await reloadTree()
      // 正打开着被移动的文章：地址跟着换到新路径，内容不跳转
      if (selectedPath === srcPath) applyPath(moved.path)
    })

  const startEdit = () => {
    if (!content) return
    setDraft(content.raw)
    setPreviewHtml(null)
    setEditing(true)
  }

  const cancelEdit = () => {
    setEditing(false)
    setPreviewHtml(null)
    setDraft('')
  }

  const togglePreview = () =>
    runAction(async () => {
      if (previewHtml !== null) {
        setPreviewHtml(null)
        return
      }
      const r = await renderArticlePreview(draft)
      setPreviewHtml(r.content)
    })

  const persist = async (path: string) => {
    await saveArticleContent(path, draft)
    await Promise.all([reloadContent(path), reloadTree()])
    setEditing(false)
    setPreviewHtml(null)
  }

  // R9：保存前重取一次 modified，别的窗口/进程改过就不静默覆盖（D12）
  const submitSave = () =>
    runAction(async () => {
      if (!selectedPath) return
      const fresh = await fetchArticleContent(selectedPath)
      if (content && fresh.modified !== content.modified) {
        setConflictOpen(true)
        return
      }
      await persist(selectedPath)
    })

  const overwriteSave = () => {
    if (!selectedPath) return
    const path = selectedPath
    setConflictOpen(false)
    void runAction(() => persist(path))
  }

  const discardAndLeave = () => {
    const target = pendingSwitch
    setPendingSwitch(null)
    setEditing(false)
    setDraft('')
    setPreviewHtml(null)
    applyPath(target?.path ?? null)
  }

  const filteredFiles = useMemo(() => {
    const kw = filter.trim().toLowerCase()
    if (!kw) return null
    const out: ArticleTreeNode[] = []
    const walk = (nodes: ArticleTreeNode[]) => {
      for (const n of nodes) {
        if (n.type === 'file' && n.name.toLowerCase().includes(kw)) out.push(n)
        if (n.children) walk(n.children)
      }
    }
    walk(tree)
    return out
  }, [filter, tree])

  return (
    <SplitView>
      <SidePanel
        title="目录"
        actions={
          <>
            <Button
              variant="ghost"
              size="icon"
              className="size-7"
              data-testid="article-new-doc"
              aria-label="新建文档"
              title="新建文档"
              disabled={busy}
              onClick={handleCreateDocument}
            >
              <Plus className="size-4" />
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="size-7"
              data-testid="article-new-folder"
              aria-label="新建文件夹"
              title="新建文件夹"
              disabled={busy}
              onClick={handleCreateFolder}
            >
              <FolderPlus className="size-4" />
            </Button>
          </>
        }
        search={{
          value: filter,
          onChange: setFilter,
          placeholder: '搜索文章…',
          testId: 'article-search',
        }}
        footer={
          actionError ? (
            <p
              data-testid="article-action-error"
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
        ) : filteredFiles ? (
          filteredFiles.length === 0 ? (
            <p className="px-2 py-2 text-sm text-muted-foreground">没有匹配的文章</p>
          ) : (
            filteredFiles.map((node) => (
              <ListRow
                key={node.path}
                testId={`article-file-${node.name}`}
                selected={selectedPath === node.path}
                onClick={() => selectPath(node.path)}
                className="gap-2"
              >
                <FileText className="size-4 shrink-0" aria-hidden />
                <span className="truncate">{stripMd(node.name)}</span>
              </ListRow>
            ))
          )
        ) : tree.length === 0 ? (
          <p data-testid="article-empty" className="px-2 py-2 text-sm text-muted-foreground">
            暂无文章
          </p>
        ) : (
          <FileTree
            nodes={tree}
            selectedPath={selectedPath}
            openMap={openMap}
            onToggle={toggleFolder}
            onSelect={selectPath}
            rowTestId={(node) =>
              node.type === 'folder' ? `article-folder-${node.name}` : `article-file-${node.name}`
            }
            toggleTestId={(node) => `article-folder-toggle-${node.name}`}
            sortable
            rootPath={rootPath}
            onReorder={handleReorderNodes}
            onMoveFile={handleMoveFile}
          />
        )}
      </SidePanel>


      <SplitMain className="flex-1 overflow-hidden">
        {selectedNode?.type === 'folder' ? (
          <Card className="flex flex-1 flex-col overflow-hidden">
            <div className="flex items-center gap-2 border-b border-border px-6 py-3">
              <Folder className="size-5 text-muted-foreground" aria-hidden />
              <h1 data-testid="article-folder-title" className="text-xl font-semibold">
                {selectedNode.name}
              </h1>
              <Badge variant="secondary">文件夹</Badge>
              <div className="ml-auto flex items-center gap-1">
                <Button
                  variant="ghost"
                  size="sm"
                  data-testid="article-rename"
                  disabled={busy}
                  onClick={handleRename}
                >
                  重命名
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  data-testid="article-delete"
                  className="text-destructive"
                  disabled={busy}
                  onClick={() => setDeleteTarget(selectedNode)}
                >
                  <Trash2 className="mr-1 size-4" />
                  删除
                </Button>
              </div>
            </div>
            <div className="p-6 text-sm text-muted-foreground">
              <p data-testid="article-folder-path">{selectedNode.path}</p>
              <p className="mt-2">
                子项：{selectedNode.children?.length ?? 0} 个。右侧「编辑」只对文章可用；文件夹可直接新建文档。
              </p>
              <Button
                className="mt-4"
                size="sm"
                data-testid="article-new-doc-in-folder"
                disabled={busy}
                onClick={handleCreateDocument}
              >
                <Plus className="mr-1 size-4" />
                在此新建文档
              </Button>
            </div>
          </Card>
        ) : selectedPath ? (
          contentLoading ? (
            <p className="p-6 text-sm text-muted-foreground">加载中…</p>
          ) : contentError ? (
            <p className="p-6 text-sm text-destructive">{contentError}</p>
          ) : content ? (
            <Card className="flex flex-1 flex-col overflow-hidden">
              <div className="flex items-center gap-2 border-b border-border px-6 py-3">
                <h1 data-testid="article-title" className="text-xl font-semibold">
                  {content.title}
                </h1>
                <Badge variant="secondary">文章</Badge>
                <div className="ml-auto flex items-center gap-1">
                  {editing ? (
                    <>
                      <Button
                        variant="ghost"
                        size="sm"
                        data-testid="article-preview-toggle"
                        disabled={busy}
                        onClick={togglePreview}
                      >
                        <Eye className="mr-1 size-4" />
                        {previewHtml === null ? '预览' : '继续改'}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        data-testid="article-cancel-edit"
                        disabled={busy}
                        onClick={cancelEdit}
                      >
                        <X className="mr-1 size-4" />
                        取消
                      </Button>
                      <Button
                        size="sm"
                        data-testid="article-save"
                        disabled={busy}
                        onClick={submitSave}
                      >
                        <Save className="mr-1 size-4" />
                        保存
                      </Button>
                    </>
                  ) : (
                    <>
                      <Button
                        variant="ghost"
                        size="sm"
                        data-testid="article-edit"
                        onClick={startEdit}
                      >
                        <Pencil className="mr-1 size-4" />
                        编辑
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        data-testid="article-rename"
                        disabled={busy}
                        onClick={handleRename}
                      >
                        重命名
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        data-testid="article-delete"
                        className="text-destructive"
                        disabled={busy}
                        onClick={() => setDeleteTarget(selectedNode)}
                      >
                        <Trash2 className="mr-1 size-4" />
                        删除
                      </Button>
                    </>
                  )}
                </div>
              </div>
              {editing ? (
                previewHtml !== null ? (
                  <ScrollArea className="flex-1">
                    <div
                      data-testid="article-preview"
                      className="md-body prose prose-neutral max-w-none p-6"
                      dangerouslySetInnerHTML={{ __html: previewHtml }}
                    />
                  </ScrollArea>
                ) : (
                  <MarkdownEditor
                    value={draft}
                    onChange={setDraft}
                    onSave={submitSave}
                    testId="article-draft"
                    className="m-4"
                  />
                )
              ) : (
                <ScrollArea className="flex-1">
                  {/* v1.10.0 D1/D2：阅读态用服务端渲染好的 content，前端不再自己解析 Markdown */}
                  <article
                    data-testid="article-prose"
                    className="md-body prose prose-neutral max-w-none p-6"
                    dangerouslySetInnerHTML={{ __html: content.content }}
                  />
                </ScrollArea>
              )}
            </Card>
          ) : null
        ) : (
          <div className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground">
            请在左侧选择一篇文章
          </div>
        )}
      </SplitMain>

      {/* 新建文件夹 / 重命名 共用名称弹窗 */}
      <Dialog
        open={nameDialog !== null}
        onOpenChange={(open) => {
          if (!open) setNameDialog(null)
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              {nameDialog?.mode === 'rename' ? '重命名' : '新建文件夹'}
            </DialogTitle>
          </DialogHeader>
          <Input
            data-testid="article-name-input"
            autoFocus
            value={nameDialog?.value ?? ''}
            onChange={(e) =>
              setNameDialog((prev) => (prev ? { ...prev, value: e.target.value } : prev))
            }
            onKeyDown={(e) => {
              if (e.key === 'Enter') submitNameDialog()
            }}
            placeholder={nameDialog?.mode === 'rename' ? '新名称' : '文件夹名称'}
          />
          <DialogFooter>
            <Button
              variant="outline"
              data-testid="article-name-cancel"
              onClick={() => setNameDialog(null)}
            >
              取消
            </Button>
            <Button data-testid="article-name-confirm" disabled={busy} onClick={submitNameDialog}>
              确定
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 删除确认 */}
      <AlertDialog
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              删除{deleteTarget?.type === 'folder' ? '文件夹' : '文章'}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {deleteTarget?.type === 'folder'
                ? `「${deleteTarget?.name}」及其下所有内容会被删除，不可恢复。`
                : `「${deleteTarget ? stripMd(deleteTarget.name) : ''}」会被删除，不可恢复。`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="article-delete-cancel">取消</AlertDialogCancel>
            <AlertDialogAction data-testid="article-delete-confirm" onClick={submitDelete}>
              删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* v1.10.0 R8：未保存修改时的切换确认（取消 → 原地不动，草稿保留） */}
      <AlertDialog
        open={pendingSwitch !== null}
        onOpenChange={(open) => {
          if (!open) setPendingSwitch(null)
        }}
      >
        <AlertDialogContent data-testid="article-unsaved-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>有未保存的修改</AlertDialogTitle>
            <AlertDialogDescription>
              离开这篇会丢掉当前的编辑内容。要放弃修改并切换吗？
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="article-unsaved-stay">留在此页</AlertDialogCancel>
            <AlertDialogAction data-testid="article-unsaved-discard" onClick={discardAndLeave}>
              放弃修改
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* v1.10.0 R9/D12：保存前发现文件被外部改过 —— 不静默覆盖 */}
      <AlertDialog open={conflictOpen} onOpenChange={setConflictOpen}>
        <AlertDialogContent data-testid="article-conflict-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>文件已被外部修改</AlertDialogTitle>
            <AlertDialogDescription>
              这篇 Markdown 在你编辑期间被别处改过。继续保存会用当前草稿覆盖那一版，不可恢复。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="article-conflict-cancel">先不保存</AlertDialogCancel>
            <AlertDialogAction data-testid="article-conflict-overwrite" onClick={overwriteSave}>
              用草稿覆盖
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SplitView>
  )
}



