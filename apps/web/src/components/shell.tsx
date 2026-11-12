import { useState } from 'react'
import { NavLink, Outlet } from 'react-router-dom'
import {
  BookOpen,
  Clock,
  FileText,
  ImageIcon,
  ListTodo,
  Plus,
  Settings,
  Users,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Separator } from '@/components/ui/separator'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'

// v1.7.0 R1 左栏 7 项（不含 记忆/共享中心/自动化，见 O17/A1）。
const NAV_ITEMS = [
  { to: '/article', label: '文章', icon: FileText },
  { to: '/picture', label: '图片', icon: ImageIcon },
  { to: '/wiki', label: '知识库', icon: BookOpen },
  { to: '/roles', label: '角色', icon: Users },
  { to: '/todo', label: '待办（需求）', icon: ListTodo },
  { to: '/scheduler', label: '定时任务', icon: Clock },
] as const

const PROJECT_VIEW_KEY = 'plw.project-view'

export function Shell() {
  const [projectView, setProjectView] = useState<'grouped' | 'flat'>(
    () => (localStorage.getItem(PROJECT_VIEW_KEY) === 'flat' ? 'flat' : 'grouped')
  )
  const [projectDialogOpen, setProjectDialogOpen] = useState(false)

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

        <nav
          data-testid="nav"
          className="flex flex-col gap-1 overflow-y-auto p-2"
        >
          {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              data-testid={`nav${to.replace('/', '-')}`}
              className={({ isActive }) =>
                cn(
                  'flex h-[34px] items-center gap-2 rounded-lg px-3 text-sm font-medium transition-colors',
                  isActive
                    ? 'bg-primary text-primary-foreground'
                    : 'text-muted-foreground hover:bg-accent hover:text-accent-foreground'
                )
              }
            >
              <Icon className="size-4 shrink-0" aria-hidden />
              <span className="truncate">{label}</span>
            </NavLink>
          ))}
        </nav>

        <Separator className="my-2" />

        <div className="flex flex-col gap-1 px-3 pb-2">
          <div className="flex h-[34px] items-center justify-between px-1 text-sm font-medium">
            <span className="text-muted-foreground">项目</span>
            <Dialog open={projectDialogOpen} onOpenChange={setProjectDialogOpen}>
              <Button
                variant="ghost"
                size="icon"
                data-testid="project-add"
                className="size-7"
                aria-label="新建项目"
                onClick={() => setProjectDialogOpen(true)}
              >
                <Plus className="size-4" />
              </Button>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>新建项目</DialogTitle>
                </DialogHeader>
                <p className="text-sm text-muted-foreground">
                  项目功能 R3 接入。
                </p>
              </DialogContent>
            </Dialog>
          </div>

          <Tabs
            value={projectView}
            onValueChange={(v) => {
              const next = v === 'flat' ? 'flat' : 'grouped'
              setProjectView(next)
              localStorage.setItem(PROJECT_VIEW_KEY, next)
            }}
          >
            <TabsList className="h-8 w-full">
              <TabsTrigger value="grouped" className="flex-1 text-xs">
                分组
              </TabsTrigger>
              <TabsTrigger value="flat" className="flex-1 text-xs">
                平铺
              </TabsTrigger>
            </TabsList>
          </Tabs>

          <p data-testid="project-empty" className="px-1 pt-2 text-xs text-muted-foreground">
            项目区为空…
          </p>
        </div>

        <Separator className="my-2" />

        <div className="mt-auto flex flex-col gap-1 p-2">
          <NavLink
            to="/settings"
            data-testid="nav-settings"
            className={({ isActive }) =>
              cn(
                'flex h-[34px] items-center gap-2 rounded-lg px-3 text-sm font-medium transition-colors',
                isActive
                  ? 'bg-primary text-primary-foreground'
                  : 'text-muted-foreground hover:bg-accent hover:text-accent-foreground'
              )
            }
          >
            <Settings className="size-4 shrink-0" aria-hidden />
            <span>设置</span>
          </NavLink>
        </div>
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
      <p className="text-sm text-muted-foreground">R2 接入</p>
    </div>
  )
}
