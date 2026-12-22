// 文件/目录树（v1.10.1 从文章页、图片页两处抽出；支持拖拽排序/移动）。
//
// 职责边界：
//   - 只负责「层级 + 折叠 + 选中」的渲染，不认任何后端字段语义；
//   - 展开状态由调用方持有（`openMap`），因为有的页面要持久化、有的不要；
//   - testid 由调用方给：两个页面各自的 e2e 契约不动；
//   - 拖拽用通用组件库 @dnd-kit，排序 / 换文件夹的结果通过回调交给页面层落库。
import { useRef, useState } from 'react'
import {
  closestCenter,
  DndContext,
  DragOverlay,
  PointerSensor,
  useDroppable,
  useSensor,
  useSensors,
  type DragEndEvent,
  type DragStartEvent,
} from '@dnd-kit/core'
import {
  arrayMove,
  SortableContext,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { ChevronRight, FileText, Folder, FolderOpen } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { ROW_HOVER_CLASS, ROW_SELECTED_CLASS, ROW_HEIGHT_CLASS, TREE_INDENT_PX } from './tokens'

export type FileNode = {
  name: string
  path: string
  type: 'file' | 'folder'
  icon?: string
  children?: FileNode[]
}

type FileTreeProps = {
  nodes: FileNode[]
  selectedPath: string | null
  openMap: Record<string, boolean>
  onToggle: (path: string) => void
  onSelect: (path: string) => void
  /** 默认 true；图片页只要目录，传 false */
  showFiles?: boolean
  /** 目录/文件行的 testid；返回 null 表示不挂 */
  rowTestId?: (node: FileNode) => string | null
  /** 折叠箭头的 testid（可选） */
  toggleTestId?: (node: FileNode) => string | null
  /** 开启鼠标拖拽排序 / 拖入文件夹（文章页） */
  sortable?: boolean
  /** 树根目录绝对路径（拖回根目录时使用；缺省从顶层节点推导） */
  rootPath?: string | null
  /** 同级重排：parentPath 下子项的新顺序（路径列表） */
  onReorder?: (parentPath: string, orderedPaths: string[]) => void
  /** 文件换文件夹（可带目标文件夹内的顺序） */
  onMoveFile?: (srcPath: string, targetFolder: string, orderedPaths: string[]) => void
}

type RowProps = Omit<
  FileTreeProps,
  'nodes' | 'sortable' | 'rootPath' | 'onReorder' | 'onMoveFile'
>

type RowInfo = {
  node: FileNode
  parentPath: string
  siblings: FileNode[]
  index: number
}

const ROOT_DROP_ID = '__plw_root_drop__'

function parentDir(path: string): string {
  const idx = Math.max(path.lastIndexOf('\\'), path.lastIndexOf('/'))
  return idx > 0 ? path.slice(0, idx) : path
}

function findRowInfo(
  nodes: FileNode[],
  path: string,
  parentPath = ''
): RowInfo | null {
  const index = nodes.findIndex((n) => n.path === path)
  if (index >= 0) {
    return { node: nodes[index], parentPath, siblings: nodes, index }
  }
  for (const n of nodes) {
    if (n.children?.length) {
      const hit = findRowInfo(n.children, path, n.path)
      if (hit) return hit
    }
  }
  return null
}

type FolderRowProps = {
  node: FileNode
  depth: number
  open: boolean
  active: boolean
  testId?: string
  toggleTestId?: string
  onToggle: (path: string) => void
  onSelect: (path: string) => void
}

function FolderRow({
  node,
  depth,
  open,
  active,
  testId,
  toggleTestId,
  onToggle,
  onSelect,
}: FolderRowProps) {
  return (
    <div
      className={cn(
        'flex',
        ROW_HEIGHT_CLASS,
        'items-center rounded-md',
        active ? ROW_SELECTED_CLASS : ROW_HOVER_CLASS
      )}
      style={{ paddingLeft: 4 + depth * TREE_INDENT_PX }}
    >
      <Button
        variant="ghost"
        size="icon"
        data-testid={toggleTestId}
        aria-label={open ? '收起' : '展开'}
        className="size-5 shrink-0"
        onClick={(e) => {
          e.stopPropagation()
          onToggle(node.path)
        }}
      >
        <ChevronRight
          className={cn('size-3 shrink-0 transition-transform', open && 'rotate-90')}
          aria-hidden
        />
      </Button>
      <Button
        variant="ghost"
        data-testid={testId}
        onClick={() => onSelect(node.path)}
        className="h-auto min-w-0 flex-1 justify-start gap-1 px-0 py-1 text-left text-sm font-normal hover:bg-transparent"
      >
        {open ? (
          <FolderOpen className="size-4 shrink-0" aria-hidden />
        ) : (
          <Folder className="size-4 shrink-0" aria-hidden />
        )}
        <span className="truncate">{node.name}</span>
      </Button>
    </div>
  )
}

type FileRowProps = {
  node: FileNode
  depth: number
  active: boolean
  testId?: string
  onSelect: (path: string) => void
}

function FileRow({ node, depth, active, testId, onSelect }: FileRowProps) {
  return (
    <Button
      variant="ghost"
      data-testid={testId}
      onClick={() => onSelect(node.path)}
      className={cn(
        'flex w-full items-center justify-start gap-2 px-2 text-sm',
        ROW_HEIGHT_CLASS,
        active
          ? `${ROW_SELECTED_CLASS} hover:bg-primary hover:text-primary-foreground`
          : 'text-foreground'
      )}
      style={{ paddingLeft: 8 + depth * TREE_INDENT_PX }}
    >
      <FileText className="size-4 shrink-0" aria-hidden />
      <span className="truncate">{node.name.replace(/\.md$/, '')}</span>
    </Button>
  )
}

function TreeNode({
  node,
  depth,
  selectedPath,
  openMap,
  onToggle,
  onSelect,
  showFiles = true,
  rowTestId,
  toggleTestId,
}: RowProps & { node: FileNode; depth: number }) {
  const testId = rowTestId?.(node) ?? undefined

  if (node.type === 'folder') {
    const open = openMap[node.path] ?? true
    return (
      <div>
        <FolderRow
          node={node}
          depth={depth}
          open={open}
          active={selectedPath === node.path}
          testId={testId}
          toggleTestId={toggleTestId?.(node) ?? undefined}
          onToggle={onToggle}
          onSelect={onSelect}
        />
        {open &&
          node.children?.map((child) => (
            <TreeNode
              key={child.path}
              node={child}
              depth={depth + 1}
              selectedPath={selectedPath}
              openMap={openMap}
              onToggle={onToggle}
              onSelect={onSelect}
              showFiles={showFiles}
              rowTestId={rowTestId}
              toggleTestId={toggleTestId}
            />
          ))}
      </div>
    )
  }

  if (!showFiles) return null

  return (
    <FileRow
      node={node}
      depth={depth}
      active={selectedPath === node.path}
      testId={testId}
      onSelect={onSelect}
    />
  )
}

type SortableNodeProps = RowProps & {
  node: FileNode
  depth: number
  parentPath: string
}

function SortableTreeNode({
  node,
  depth,
  parentPath,
  selectedPath,
  openMap,
  onToggle,
  onSelect,
  showFiles = true,
  rowTestId,
  toggleTestId,
}: SortableNodeProps) {
  const testId = rowTestId?.(node) ?? undefined
  const { listeners, setNodeRef, transform, transition, isDragging, isOver, active } =
    useSortable({
      id: node.path,
      data: { node, parentPath },
    })

  const activeData = active?.data.current as
    | { node?: FileNode; parentPath?: string }
    | undefined
  const activeNode = activeData?.node
  // 文件可拖到任意节点（同级排序 / 进入文件夹 / 跨夹排序）；文件夹只允许同级换序
  const dropOk =
    !!activeNode &&
    activeNode.path !== node.path &&
    (activeNode.type === 'file' || activeData?.parentPath === parentPath)

  const isFolder = node.type === 'folder'
  const open = openMap[node.path] ?? true
  const activeRow = selectedPath === node.path

  const row = isFolder ? (
    <FolderRow
      node={node}
      depth={depth}
      open={open}
      active={activeRow}
      testId={testId}
      toggleTestId={toggleTestId?.(node) ?? undefined}
      onToggle={onToggle}
      onSelect={onSelect}
    />
  ) : showFiles ? (
    <FileRow
      node={node}
      depth={depth}
      active={activeRow}
      testId={testId}
      onSelect={onSelect}
    />
  ) : null

  if (!row) return null

  return (
    <>
      <div
        ref={setNodeRef}
        style={{ transform: CSS.Transform.toString(transform), transition }}
        {...listeners}
        data-sortable-path={node.path}
        className={cn(
          'touch-none rounded-md',
          isDragging && 'opacity-40',
          isOver && dropOk && 'ring-2 ring-primary/50',
          isFolder && isOver && dropOk && activeNode?.type === 'file' && 'bg-primary/10'
        )}
      >
        {row}
      </div>
      {isFolder && open && (
        <SortableContext
          items={(node.children ?? []).map((c) => c.path)}
          strategy={verticalListSortingStrategy}
        >
          {node.children?.map((child) => (
            <SortableTreeNode
              key={child.path}
              node={child}
              depth={depth + 1}
              parentPath={node.path}
              selectedPath={selectedPath}
              openMap={openMap}
              onToggle={onToggle}
              onSelect={onSelect}
              showFiles={showFiles}
              rowTestId={rowTestId}
              toggleTestId={toggleTestId}
            />
          ))}
        </SortableContext>
      )}
    </>
  )
}

/** 拖拽中的跟随预览 */
function DragPreview({ node }: { node: FileNode }) {
  return (
    <div
      className={cn(
        'flex items-center gap-2 rounded-md border border-border bg-card px-2 text-sm shadow-md',
        ROW_HEIGHT_CLASS
      )}
    >
      {node.type === 'folder' ? (
        <Folder className="size-4 shrink-0" aria-hidden />
      ) : (
        <FileText className="size-4 shrink-0" aria-hidden />
      )}
      <span className="truncate">
        {node.type === 'file' ? node.name.replace(/\.md$/, '') : node.name}
      </span>
    </div>
  )
}

/** 文件在子文件夹里时，拖拽期间出现的「移到根目录」投放区 */
function RootDropZone() {
  const { setNodeRef, isOver } = useDroppable({ id: ROOT_DROP_ID })
  return (
    <div
      ref={setNodeRef}
      data-testid="article-root-drop"
      className={cn(
        'mt-1 flex h-9 items-center justify-center rounded-md border border-dashed text-xs transition-colors',
        isOver
          ? 'border-primary bg-primary/10 text-primary'
          : 'border-border text-muted-foreground'
      )}
    >
      拖到此处移到根目录
    </div>
  )
}

export default function FileTree({
  nodes,
  selectedPath,
  openMap,
  onToggle,
  onSelect,
  showFiles = true,
  rowTestId,
  toggleTestId,
  sortable = false,
  rootPath,
  onReorder,
  onMoveFile,
}: FileTreeProps) {
  const [activeId, setActiveId] = useState<string | null>(null)
  const suppressClick = useRef(false)
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } })
  )

  if (!sortable) {
    return (
      <>
        {nodes.map((node) => (
          <TreeNode
            key={node.path}
            node={node}
            depth={0}
            selectedPath={selectedPath}
            openMap={openMap}
            onToggle={onToggle}
            onSelect={onSelect}
            showFiles={showFiles}
            rowTestId={rowTestId}
            toggleTestId={toggleTestId}
          />
        ))}
      </>
    )
  }

  const topParent = rootPath ?? (nodes[0] ? parentDir(nodes[0].path) : '')
  const activeInfo = activeId ? findRowInfo(nodes, activeId) : null

  // 拖拽结束后的 click 会落在原行上，吞掉一次，避免误触发选中/折叠
  const releaseClick = () => {
    window.setTimeout(() => {
      suppressClick.current = false
    }, 0)
  }

  const guardedSelect = (path: string) => {
    if (suppressClick.current) return
    onSelect(path)
  }

  const guardedToggle = (path: string) => {
    if (suppressClick.current) return
    onToggle(path)
  }

  const handleDragStart = (event: DragStartEvent) => {
    suppressClick.current = true
    setActiveId(String(event.active.id))
  }

  const handleDragCancel = () => {
    setActiveId(null)
    releaseClick()
  }

  const handleDragEnd = (event: DragEndEvent) => {
    const { active, over } = event
    setActiveId(null)
    releaseClick()
    if (!over) return

    const activePath = String(active.id)
    const overPath = String(over.id)
    if (activePath === overPath) return

    const activeRow = findRowInfo(nodes, activePath)
    if (!activeRow) return

    // 拖到底部投放区：文件移到根目录末尾
    if (overPath === ROOT_DROP_ID) {
      if (activeRow.node.type !== 'file') return
      if (!topParent || activeRow.parentPath === topParent) return
      const ordered = [
        ...nodes.filter((n) => n.path !== activePath).map((n) => n.path),
        activePath,
      ]
      onMoveFile?.(activePath, topParent, ordered)
      return
    }

    const overRow = findRowInfo(nodes, overPath)
    if (!overRow) return

    // 文件夹：只支持同级上下换序
    if (activeRow.node.type === 'folder') {
      if (overRow.parentPath !== activeRow.parentPath) return
      const ordered = arrayMove(
        activeRow.siblings.map((n) => n.path),
        activeRow.index,
        overRow.index
      )
      onReorder?.(activeRow.parentPath, ordered)
      return
    }

    // 文件拖到文件夹上：移进该文件夹（拖到当前父文件夹 = 排到末尾）
    if (overRow.node.type === 'folder') {
      if (overRow.node.path === activeRow.parentPath) {
        const ordered = [
          ...activeRow.siblings
            .filter((n) => n.path !== activePath)
            .map((n) => n.path),
          activePath,
        ]
        onReorder?.(activeRow.parentPath, ordered)
        return
      }
      const ordered = [
        ...(overRow.node.children ?? [])
          .filter((n) => n.path !== activePath)
          .map((n) => n.path),
        activePath,
      ]
      onMoveFile?.(activePath, overRow.node.path, ordered)
      return
    }

    // 文件拖到文件上：同父 → 换序；不同父 → 换文件夹并按落点插入
    if (overRow.parentPath === activeRow.parentPath) {
      const ordered = arrayMove(
        activeRow.siblings.map((n) => n.path),
        activeRow.index,
        overRow.index
      )
      onReorder?.(activeRow.parentPath, ordered)
    } else {
      const ordered = overRow.siblings.map((n) => n.path)
      ordered.splice(overRow.index, 0, activePath)
      onMoveFile?.(activePath, overRow.parentPath, ordered)
    }
  }

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={closestCenter}
      onDragStart={handleDragStart}
      onDragEnd={handleDragEnd}
      onDragCancel={handleDragCancel}
    >
      <SortableContext
        items={nodes.map((n) => n.path)}
        strategy={verticalListSortingStrategy}
      >
        {nodes.map((node) => (
          <SortableTreeNode
            key={node.path}
            node={node}
            depth={0}
            parentPath={topParent}
            selectedPath={selectedPath}
            openMap={openMap}
            onToggle={guardedToggle}
            onSelect={guardedSelect}
            showFiles={showFiles}
            rowTestId={rowTestId}
            toggleTestId={toggleTestId}
          />
        ))}
      </SortableContext>
      {activeInfo?.node.type === 'file' &&
        topParent &&
        activeInfo.parentPath !== topParent && <RootDropZone />}
      <DragOverlay dropAnimation={null}>
        {activeInfo ? <DragPreview node={activeInfo.node} /> : null}
      </DragOverlay>
    </DndContext>
  )
}
