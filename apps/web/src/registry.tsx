import type { LucideIcon } from 'lucide-react'
import type { ReactElement } from 'react'
import {
  BookOpen,
  Clock,
  FileText,
  ImageIcon,
  ListTodo,
  Settings,
  Users,
} from 'lucide-react'
import ArticlePage from '@/pages/article'
import PicturePage from '@/pages/picture'
import WikiPage from '@/pages/wiki'
import RolesPage from '@/pages/roles'
import TodoPage from '@/pages/todo'
import RunPage from '@/pages/run'
import ChatPage from '@/pages/chat'
import ChatsPage from '@/pages/chats'
import RoutesPage from '@/pages/routes'
import SchedulerPage from '@/pages/scheduler'
import SettingsPage from '@/pages/settings'

// 壳注册表（v1.8.0 D4）：页面声明的唯一真源。
// shell.tsx 与 App.tsx 不再写任何路径字面量，加业务只改这里。

export type Owner = 'knowledge' | 'ops' | 'traveler' | 'shell'
export type Slot = 'rail' | 'footer' | 'page'

export type PageDef = {
  path: string // react-router 表达式，可带参数（如 'chat/:chatId'）
  label: string
  element: ReactElement
  owner: Owner // 归属团队/业务（仅声明，本批无运行时校验）
  slot: Slot // 'rail'=左栏 / 'footer'=底栏齿轮 / 'page'=仅注册不进菜单
  icon?: LucideIcon // rail/footer 需要图标；page 可省略
}

export const PAGES: PageDef[] = [
  { path: 'article', label: '文章', element: <ArticlePage />, owner: 'knowledge', slot: 'rail', icon: FileText },
  { path: 'picture', label: '图片', element: <PicturePage />, owner: 'ops', slot: 'rail', icon: ImageIcon },
  { path: 'wiki', label: '知识库', element: <WikiPage />, owner: 'knowledge', slot: 'rail', icon: BookOpen },
  { path: 'roles', label: '角色', element: <RolesPage />, owner: 'traveler', slot: 'rail', icon: Users },
  { path: 'todo', label: '待办（需求）', element: <TodoPage />, owner: 'ops', slot: 'rail', icon: ListTodo },
  { path: 'run', label: '执行', element: <RunPage />, owner: 'traveler', slot: 'page' },
  { path: 'chat/:chatId', label: '对话', element: <ChatPage />, owner: 'traveler', slot: 'page' },
  { path: 'routes', label: '路由', element: <RoutesPage />, owner: 'traveler', slot: 'page' },
  { path: 'chats', label: '会话', element: <ChatsPage />, owner: 'traveler', slot: 'page' },
  { path: 'scheduler', label: '定时任务', element: <SchedulerPage />, owner: 'ops', slot: 'rail', icon: Clock },
  { path: 'settings', label: '设置', element: <SettingsPage />, owner: 'shell', slot: 'footer', icon: Settings },
]

// 左栏主菜单（顺序即 PAGES 顺序）。
export const RAIL = PAGES.filter(
  (p): p is PageDef & { icon: LucideIcon } => p.slot === 'rail'
)

// 底栏项（当前仅 settings 齿轮）。
export const FOOTER = PAGES.filter(
  (p): p is PageDef & { icon: LucideIcon } => p.slot === 'footer'
)

export const DEFAULT_PATH = 'article'

// 开发态断言：path 唯一 + 条目/左栏数量恒定，防误增删。
if (import.meta.env.DEV) {
  const seen = new Set<string>()
  for (const p of PAGES) {
    if (seen.has(p.path)) {
      throw new Error(`[registry] path 重复: ${p.path}`)
    }
    seen.add(p.path)
  }
  if (PAGES.length !== 11) {
    throw new Error(`[registry] 条目数应为 11，实际 ${PAGES.length}`)
  }
  if (RAIL.length !== 6) {
    throw new Error(`[registry] 左栏应为 6 项，实际 ${RAIL.length}`)
  }
}
