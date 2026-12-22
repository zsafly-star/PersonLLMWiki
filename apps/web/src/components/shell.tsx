import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { cn } from '@/lib/utils'
import { navRowClass } from '@/components/composed/NavRow'
import { FOOTER, PAGES, RAIL, SHARED, isSharedPath } from '@/registry'

// v1.9.0 D4：记住共享页上次停留的选项卡，避免每次落回第一个。
const LAST_CHILD_KEY = 'plw.last-child'

function readLastChild(): Record<string, string> {
  try {
    const raw = localStorage.getItem(LAST_CHILD_KEY)
    return raw ? (JSON.parse(raw) as Record<string, string>) : {}
  } catch {
    return {}
  }
}

function saveLastChild(regionId: string, path: string) {
  try {
    const next = { ...readLastChild(), [regionId]: path }
    localStorage.setItem(LAST_CHILD_KEY, JSON.stringify(next))
  } catch {
    // localStorage 不可用时静默降级（只丢"记住上次"）
  }
}

export function Shell() {
  const location = useLocation()

  const currentPath = location.pathname.replace(/^\/+/, '').split('/')[0]
  const inShared = isSharedPath(currentPath)
  const lastChild = readLastChild()
  const tabs = inShared
    ? SHARED.paths
        .map((p) => PAGES.find((x) => x.path === p))
        .filter((p): p is (typeof PAGES)[number] => Boolean(p))
    : []

  return (
    <div
      data-testid="shell"
      className="flex h-screen w-full overflow-hidden bg-background text-foreground"
    >
      <aside
        data-testid="left-rail"
        className="flex w-56 shrink-0 flex-col border-r border-border bg-muted/30"
      >
        <nav
          data-testid="nav"
          className="flex flex-col gap-1 overflow-y-auto p-2 pt-3"
        >
          {RAIL.map(({ path, label, icon: Icon }) => (
            <NavLink
              key={path}
              to={`/${path}`}
              data-testid={`nav-${path}`}
              className={({ isActive }) => navRowClass(isActive, 'gap-2')}
            >
              <Icon className="size-4 shrink-0" aria-hidden />
              <span className="truncate">{label}</span>
            </NavLink>
          ))}

          <NavLink
            // lastChild.shared 可能是已下线页（如 v2.1 裁撤的 todo）：不在 SHARED.paths 里就走 fallback
            to={`/${
              SHARED.paths.includes(lastChild.shared as (typeof SHARED.paths)[number])
                ? lastChild.shared
                : SHARED.fallback
            }`}
            data-testid="nav-shared"
            className={({ isActive }) => navRowClass(isActive || inShared, 'gap-2')}
          >
            <SHARED.icon className="size-4 shrink-0" aria-hidden />
            <span className="truncate">{SHARED.label}</span>
          </NavLink>
        </nav>

        <div className="mt-auto flex flex-col gap-1 p-2">
          {FOOTER.map(({ path, label, icon: Icon }) => (
            <NavLink
              key={path}
              to={`/${path}`}
              data-testid={`nav/${path}`.replace('/', '-')}
              className={({ isActive }) => navRowClass(isActive, 'gap-2')}
            >
              <Icon className="size-4 shrink-0" aria-hidden />
              <span>{label}</span>
            </NavLink>
          ))}
        </div>
      </aside>

      <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
        {inShared && (
          <div
            data-testid="tabbar"
            className="flex h-12 shrink-0 items-center gap-1 border-b border-border px-3"
          >
            {tabs.map((t) => (
              <NavLink
                key={t.path}
                to={`/${t.path}`}
                data-testid={`tab-${t.path}`}
                onClick={() => saveLastChild('shared', t.path)}
                className={({ isActive }) =>
                  cn(
                    'rounded-full px-3 py-1 text-sm transition-colors',
                    isActive
                      ? 'bg-primary/10 font-semibold text-primary'
                      : 'text-muted-foreground hover:bg-accent hover:text-accent-foreground'
                  )
                }
              >
                {t.label}
              </NavLink>
            ))}
          </div>
        )}
        <div className="min-h-0 flex-1 overflow-hidden">
          <Outlet />
        </div>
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
