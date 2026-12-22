// 两栏页面骨架（v1.10.1 P4）：`SplitView` 是外壳，`SplitMain` 是右主区。
//
// 拆成两个小组件而不是"side/main 两个 prop"，是为了让既有页面只改 4 行包装标签，
// 不必把整块左栏 JSX 搬进属性里（搬家最容易搬出缩进和括号错误）。
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

export function SplitView({
  children,
  className,
  testId,
}: {
  children: ReactNode
  className?: string
  testId?: string
}) {
  return (
    <div data-testid={testId} className={cn('flex h-full w-full gap-4 p-4', className)}>
      {children}
    </div>
  )
}

export function SplitMain({
  children,
  className,
}: {
  children: ReactNode
  className?: string
}) {
  return <main className={cn('flex min-w-0 flex-1 flex-col', className)}>{children}</main>
}
