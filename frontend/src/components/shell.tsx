import { NavLink, Outlet } from 'react-router-dom'
import {
  BookOpen,
  Brain,
  FileText,
  ImageIcon,
  ListTodo,
  Settings,
  Share2,
  Zap,
} from 'lucide-react'
import { cn } from '@/lib/utils'

const NAV_ITEMS = [
  { to: '/wiki', label: '知识库', icon: BookOpen },
  { to: '/memory', label: '记忆', icon: Brain },
  { to: '/article', label: '文章', icon: FileText },
  { to: '/picture', label: '图片', icon: ImageIcon },
  { to: '/todo', label: '待办', icon: ListTodo },
  { to: '/automation', label: '自动化', icon: Zap },
  { to: '/shared', label: '共享中心', icon: Share2 },
  { to: '/settings', label: '设置', icon: Settings },
] as const

export function Shell() {
  return (
    <div
      data-testid="shell"
      className="flex h-screen w-full overflow-hidden bg-background text-foreground"
    >
      <aside
        data-testid="left-rail"
        className="flex w-56 shrink-0 flex-col border-r border-border bg-muted/30"
      >
        <div className="flex h-14 items-center border-b border-border px-4 text-sm font-semibold">
          PersonLLMWiki
        </div>
        <nav className="flex flex-1 flex-col gap-1 overflow-y-auto p-2">
          {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              data-testid={`nav${to.replace('/', '-')}`}
              className={({ isActive }) =>
                cn(
                  'flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium transition-colors',
                  isActive
                    ? 'bg-primary text-primary-foreground'
                    : 'text-muted-foreground hover:bg-accent hover:text-accent-foreground',
                )
              }
            >
              <Icon className="size-4" aria-hidden />
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>
      </aside>
      <main className="flex flex-1 flex-col overflow-hidden">
        <Outlet />
      </main>
    </div>
  )
}

export function PagePlaceholder({ title }: { title: string }) {
  return (
    <div
      data-testid="page-placeholder"
      className="flex flex-1 flex-col items-center justify-center gap-2 p-6"
    >
      <h1 data-testid="page-title" className="text-2xl font-semibold">
        {title}
      </h1>
      <p className="text-sm text-muted-foreground">
        v1.7.0 R0 竖切骨架——业务页面从 R1 开始接入。
      </p>
    </div>
  )
}
