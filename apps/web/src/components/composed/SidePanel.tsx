// 左栏面板壳（v1.10.1）：标题行（+图标/计数/操作）+ 可选搜索 + 可选筛选行 + 可选提示条
//                  + 滚动区（或普通滚动容器）+ 可选页脚。
//
// 覆盖两栏页面的所有左面板：文章目录、图片目录、知识库概念/来源、Memory。
// 页面只提供内容；间距、边框、空态位置在壳里。
// 右边缘带拖拽手柄（v1.15.x）：可拉宽/收窄，宽度按面板记忆到 localStorage。
import { useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import { cn } from '@/lib/utils'

type SearchProps = {
  value: string
  onChange: (next: string) => void
  placeholder: string
  testId?: string
}

type SidePanelProps = {
  title: ReactNode
  /** 标题前的图标（Memory 用） */
  icon?: ReactNode
  count?: ReactNode
  actions?: ReactNode
  /** 默认宽度类（首次打开时的初始宽度） */
  width?: string
  /** 记忆宽度的 key，默认取字符串 title */
  resizeKey?: string
  search?: SearchProps
  /** 搜索下方的整行筛选（知识库来源的 kind chips / Memory 的 Select） */
  filters?: ReactNode
  /** 列表上方的提示条（如"记忆在 Memory 页管理"） */
  notice?: ReactNode
  /** 滚动区内容容器的 testid */
  bodyTestId?: string
  bodyClassName?: string
  /**
   * true（默认）= Radix ScrollArea；false = 普通 overflow-y-auto。
   * Memory 必须用 false：Radix 的 Viewport 是 display:table，truncate 会失效。
   */
  scrollBody?: boolean
  footer?: ReactNode
  className?: string
  children: ReactNode
}

const MIN_WIDTH = 200
const MAX_WIDTH = 720
const KEYBOARD_STEP = 16
const WIDTH_BY_CLASS: Record<string, number> = { 'w-64': 256, 'w-72': 288, 'w-80': 320 }

function defaultWidthOf(width?: string): number {
  if (width && WIDTH_BY_CLASS[width]) return WIDTH_BY_CLASS[width]
  if (width && /^w-\d+$/.test(width)) return Number(width.slice(2)) * 4
  return 256
}

function clampWidth(px: number): number {
  const viewportMax = typeof window === 'undefined' ? MAX_WIDTH : window.innerWidth - 480
  const max = Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, viewportMax))
  return Math.round(Math.min(max, Math.max(MIN_WIDTH, px)))
}

function storageKeyOf(key: string): string {
  return `plw.side-panel.${key}`
}

function loadWidth(key: string, fallback: number): number {
  try {
    const raw = window.localStorage.getItem(storageKeyOf(key))
    const parsed = raw === null ? NaN : Number(raw)
    return Number.isFinite(parsed) ? clampWidth(parsed) : clampWidth(fallback)
  } catch {
    return clampWidth(fallback)
  }
}

function persistWidth(key: string, px: number) {
  try {
    window.localStorage.setItem(storageKeyOf(key), String(Math.round(px)))
  } catch {
    // localStorage 不可用时只影响记忆，不影响拖拽
  }
}

export default function SidePanel({
  title,
  icon,
  count,
  actions,
  width = 'w-64',
  resizeKey,
  search,
  filters,
  notice,
  bodyTestId,
  bodyClassName,
  scrollBody = true,
  footer,
  className,
  children,
}: SidePanelProps) {
  const key = resizeKey ?? (typeof title === 'string' ? title : 'side')
  const fallbackWidth = defaultWidthOf(width)
  const [panelWidth, setPanelWidth] = useState(() => loadWidth(key, fallbackWidth))
  const widthRef = useRef(panelWidth)
  const dragRef = useRef<{ x: number; w: number } | null>(null)

  const applyWidth = (next: number) => {
    const clamped = clampWidth(next)
    widthRef.current = clamped
    setPanelWidth(clamped)
    return clamped
  }

  const startDrag = (e: PointerEvent<HTMLDivElement>) => {
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    dragRef.current = { x: e.clientX, w: widthRef.current }
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
  }

  const onDrag = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current) return
    applyWidth(dragRef.current.w + e.clientX - dragRef.current.x)
  }

  const endDrag = (e: PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current) return
    dragRef.current = null
    document.body.style.cursor = ''
    document.body.style.userSelect = ''
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId)
    }
    persistWidth(key, widthRef.current)
  }

  const resetWidth = () => {
    persistWidth(key, applyWidth(fallbackWidth))
  }

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
    e.preventDefault()
    const next = applyWidth(
      widthRef.current + (e.key === 'ArrowRight' ? KEYBOARD_STEP : -KEYBOARD_STEP)
    )
    persistWidth(key, next)
  }

  const body = (
    <div data-testid={bodyTestId} className={cn('p-2', bodyClassName)}>
      {children}
    </div>
  )

  return (
    <div className="relative flex shrink-0" style={{ width: panelWidth }}>
      <Card className={cn('flex h-full w-full flex-col overflow-hidden', className)}>
        <div className="flex items-center justify-between border-b border-border px-3 py-2">
          <div className="flex min-w-0 items-center gap-2">
            {icon}
            <span className="truncate text-sm font-medium">{title}</span>
            {count !== undefined && (
              <span className="text-xs text-muted-foreground">{count}</span>
            )}
          </div>
          {actions && <div className="flex items-center gap-1">{actions}</div>}
        </div>
        {search && (
          <div className="border-b border-border px-2 py-2">
            <Input
              data-testid={search.testId}
              placeholder={search.placeholder}
              value={search.value}
              onChange={(e) => search.onChange(e.target.value)}
              className="h-8 text-xs"
            />
          </div>
        )}
        {filters && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-border px-2 py-1.5">
            {filters}
          </div>
        )}
        {notice}
        {scrollBody ? (
          <ScrollArea className="flex-1">{body}</ScrollArea>
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto">{body}</div>
        )}
        {footer}
      </Card>

      {/* 拖拽手柄：正好落在 SplitView 的 gap-4（16px）里，不额外占宽度 */}
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label="调整左栏宽度"
        aria-valuemin={MIN_WIDTH}
        aria-valuemax={MAX_WIDTH}
        aria-valuenow={panelWidth}
        tabIndex={0}
        data-testid="side-panel-resizer"
        title="拖动调整宽度，双击恢复默认"
        onPointerDown={startDrag}
        onPointerMove={onDrag}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        onDoubleClick={resetWidth}
        onKeyDown={onKeyDown}
        className="group absolute inset-y-0 -right-4 z-10 flex w-4 cursor-col-resize touch-none items-center justify-center focus-visible:outline-none"
      >
        <span className="h-full w-px rounded-full bg-transparent transition-colors group-hover:bg-primary/60 group-active:bg-primary group-focus-visible:bg-primary" />
      </div>
    </div>
  )
}
