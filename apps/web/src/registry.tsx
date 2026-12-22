import type { LucideIcon } from 'lucide-react'
import { lazy, Suspense, type ReactElement } from 'react'
import {
  BookOpen,
  Brain,
  Cable,
  FileText,
  ImageIcon,
  Package,
  Plug,
  Settings,
  Share2,
  Sparkles,
} from 'lucide-react'
const ArticlePage = lazy(() => import('@/pages/article'))
const ArtifactPage = lazy(() => import('@/pages/artifact'))
const ConnectorsPage = lazy(() => import('@/pages/connectors'))
const PicturePage = lazy(() => import('@/pages/picture'))
const WikiPage = lazy(() => import('@/pages/wiki'))
const SkillPage = lazy(() => import('@/pages/skill'))
const McpPage = lazy(() => import('@/pages/mcp'))
const MemoryPage = lazy(() => import('@/pages/memory'))
const SettingsPage = lazy(() => import('@/pages/settings'))
import { PagePlaceholder } from '@/components/shell'

// 新页懒加载：首屏只加载当前页（vite 已按 import() 切块）

function Lazy({ children }: { children: ReactElement }) {
  return <Suspense fallback={<PagePlaceholder title="加载中…" />}>{children}</Suspense>
}

// 壳注册表：页面声明的唯一真源。
// shell.tsx 与 App.tsx 不再写任何路径字面量，加业务只改这里。

export type Owner = 'knowledge' | 'ops' | 'shell'

// v2.1 导航模型（去掉三区导航）：
// - 'rail'   左栏直挂菜单项（知识五项）
// - 'shared' 「共享」页的选项卡（顶部 tab 条切换，不进左栏）
// - 'footer' 底栏
// - 'page'   仅注册路由，不进任何菜单
export type Slot = 'rail' | 'shared' | 'footer' | 'page'

export type PageDef = {
  path: string // react-router 表达式，可带参数
  label: string
  element: ReactElement
  owner: Owner // 归属团队/业务（仅声明，本批无运行时校验）
  slot: Slot
  icon?: LucideIcon // rail/footer 需要图标；shared/page 可省略
}

export const PAGES: PageDef[] = [
  // 左栏直挂：知识
  { path: 'article', label: '文章', element: <Lazy><ArticlePage /></Lazy>, owner: 'knowledge', slot: 'rail', icon: FileText },
  { path: 'picture', label: '图片', element: <Lazy><PicturePage /></Lazy>, owner: 'ops', slot: 'rail', icon: ImageIcon },
  { path: 'wiki', label: '知识库', element: <Lazy><WikiPage /></Lazy>, owner: 'knowledge', slot: 'rail', icon: BookOpen },
  { path: 'artifact', label: '素材', element: <Lazy><ArtifactPage /></Lazy>, owner: 'knowledge', slot: 'rail', icon: Package },
  { path: 'memory', label: 'Memory', element: <Lazy><MemoryPage /></Lazy>, owner: 'knowledge', slot: 'rail', icon: Brain },

  // 「共享」页选项卡
  { path: 'skill', label: 'Skill', element: <Lazy><SkillPage /></Lazy>, owner: 'shell', slot: 'shared', icon: Sparkles },
  { path: 'mcp', label: 'MCP', element: <Lazy><McpPage /></Lazy>, owner: 'shell', slot: 'shared', icon: Plug },

  // 底栏
  { path: 'connectors', label: '接入', element: <Lazy><ConnectorsPage /></Lazy>, owner: 'shell', slot: 'footer', icon: Cable },
  { path: 'settings', label: '设置', element: <Lazy><SettingsPage /></Lazy>, owner: 'shell', slot: 'footer', icon: Settings },
]

// 左栏直挂主菜单。
export const RAIL = PAGES.filter(
  (p): p is PageDef & { icon: LucideIcon } => p.slot === 'rail'
)

// 「共享」页：左栏入口 + 顶部选项卡。tab 顺序 = paths 顺序。
export const SHARED = {
  label: '共享',
  icon: Share2,
  paths: ['skill', 'mcp'],
  fallback: 'skill',
} as const

export function isSharedPath(path: string): boolean {
  return SHARED.paths.includes(path as (typeof SHARED.paths)[number])
}

// 底栏项。
export const FOOTER = PAGES.filter(
  (p): p is PageDef & { icon: LucideIcon } => p.slot === 'footer'
)

export const DEFAULT_PATH = 'article'

// 开发态断言：path 唯一 + 数量恒定 + 结构完整，防误增删。
if (import.meta.env.DEV) {
  const seen = new Set<string>()
  for (const p of PAGES) {
    if (seen.has(p.path)) {
      throw new Error(`[registry] path 重复: ${p.path}`)
    }
    seen.add(p.path)
  }
  if (PAGES.length !== 9) {
    throw new Error(`[registry] 条目数应为 9，实际 ${PAGES.length}`)
  }
  if (RAIL.length !== 5) {
    throw new Error(`[registry] 左栏应为 5 项，实际 ${RAIL.length}`)
  }
  if (SHARED.paths.length !== 2) {
    throw new Error(`[registry] 共享选项卡应为 2 个，实际 ${SHARED.paths.length}`)
  }
  // 共享选项卡必须都注册为 shared 槽位。
  for (const path of SHARED.paths) {
    const p = PAGES.find((x) => x.path === path)
    if (!p) throw new Error(`[registry] 共享选项卡未注册: ${path}`)
    if (p.slot !== 'shared') throw new Error(`[registry] 共享选项卡槽位应为 shared: ${path}`)
  }
}
