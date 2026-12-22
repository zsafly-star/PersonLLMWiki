// 扁平行（v1.10.1）：34px + 选中态，与 FileTree 共用 tokens。
//
// 用在「概念列表」「搜索结果的扁平列表」这类没有层级的左栏。
import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import {
  ROW_HEIGHT_CLASS,
  ROW_IDLE_CLASS,
  ROW_SELECTED_CLASS,
  ROW_SELECTED_HOVER_CLASS,
} from './tokens'

type ListRowProps = {
  selected?: boolean
  testId?: string
  title?: string
  className?: string
  onClick?: () => void
  children: ReactNode
}

export default function ListRow({
  selected = false,
  testId,
  title,
  className,
  onClick,
  children,
}: ListRowProps) {
  return (
    <Button
      variant="ghost"
      data-testid={testId}
      title={title}
      onClick={onClick}
      className={cn(
        'w-full justify-start rounded-md px-2 text-sm font-normal',
        ROW_HEIGHT_CLASS,
        selected ? `${ROW_SELECTED_CLASS} ${ROW_SELECTED_HOVER_CLASS}` : ROW_IDLE_CLASS,
        className
      )}
    >
      {children}
    </Button>
  )
}
