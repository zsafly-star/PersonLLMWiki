// 列表壳（v1.10.1 P4）：把"加载中 / 错误 / 空 / 有数据"四态和滚动容器收成一处。
//
// 之前这套 if-else 在 chats / roles / routes / run / scheduler / todo×2 / mcp / skill
// 各写了一遍（8 处），空态文案和居中方式还各不相同。列表页一律走这里。
import type { ReactNode } from 'react'
import { ScrollArea } from '@/components/ui/scroll-area'
import { CARD_GRID_CLASS } from './tokens'
import { cn } from '@/lib/utils'

type ListShellProps = {
  loading?: boolean
  error?: string | null
  isEmpty: boolean
  emptyText: string
  emptyTestId?: string
  /** 空态容器：列表页用 flex-1，占满高度的 tab 用 h-full */
  emptyFill?: 'flex-1' | 'h-full'
  /** 有数据时挂 testid 的容器 */
  bodyTestId?: string
  /** 列表项间距，默认 gap-2 */
  gap?: string
  /** 卡片墙用 grid（不用 ScrollArea，因为要自己控制 overflow） */
  layout?: 'list' | 'grid'
  /** 卡片墙的栅格类（默认 1/2/3 列；产物页用更宽的列数，见 v1.12.1） */
  gridClassName?: string
  /** 列表态 ScrollArea 的类，默认 flex-1 */
  scrollClassName?: string
  children: ReactNode
}

const GRID_CLASS = CARD_GRID_CLASS

export default function ListShell({
  loading = false,
  error = null,
  isEmpty,
  emptyText,
  emptyTestId,
  emptyFill = 'flex-1',
  bodyTestId,
  gap = 'gap-2',
  layout = 'list',
  gridClassName,
  scrollClassName = 'flex-1',
  children,
}: ListShellProps) {
  if (loading) {
    return <p className="p-6 text-sm text-muted-foreground">加载中…</p>
  }
  if (error) {
    return <p className="p-6 text-sm text-destructive">{error}</p>
  }
  if (isEmpty) {
    return (
      <div
        data-testid={emptyTestId}
        className={cn(
          'flex items-center justify-center p-6 text-sm text-muted-foreground',
          emptyFill
        )}
      >
        {emptyText}
      </div>
    )
  }
  if (layout === 'grid') {
    return (
      <div data-testid={bodyTestId} className={gridClassName ?? GRID_CLASS}>
        {children}
      </div>
    )
  }
  return (
    <ScrollArea className={scrollClassName}>
      <div data-testid={bodyTestId} className={cn('flex flex-col', gap)}>
        {children}
      </div>
    </ScrollArea>
  )
}
