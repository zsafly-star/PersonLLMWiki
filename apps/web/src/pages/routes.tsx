import { useEffect, useState } from 'react'
import {
  fetchRoles,
  fetchRoutes,
  type RouteItem,
  type RouteStep,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'

function stepRoleId(step: RouteStep): string {
  return step.role || step.actor || ''
}

export default function RoutesPage() {
  const [routes, setRoutes] = useState<RouteItem[]>([])
  const [roleNames, setRoleNames] = useState<Record<string, string>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    Promise.all([fetchRoutes(), fetchRoles()])
      .then(([r, roles]) => {
        if (cancelled) return
        setRoutes(r)
        const m: Record<string, string> = {}
        for (const role of roles) m[role.id] = role.name
        setRoleNames(m)
      })
      .catch(() => {
        if (!cancelled) setError('加载工艺路线失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  const roleLabel = (step: RouteStep): string => {
    const rid = stepRoleId(step)
    return rid ? (roleNames[rid] ?? rid) : '—'
  }

  if (loading) {
    return <p className="p-6 text-sm text-muted-foreground">加载中…</p>
  }
  if (error) {
    return <p className="p-6 text-sm text-destructive">{error}</p>
  }
  if (routes.length === 0) {
    return (
      <div
        data-testid="routes-empty"
        className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground"
      >
        暂无工艺路线
      </div>
    )
  }

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <h1 data-testid="routes-title" className="text-xl font-semibold">
        工艺路线
      </h1>
      <ScrollArea className="flex-1">
        <div data-testid="routes-list" className="flex flex-col gap-3">
          {routes.map((r) => (
            <Card
              key={r.key}
              data-testid={`route-${r.key}`}
              className="p-4"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-medium">{r.title}</span>
                <span className="font-mono text-xs text-muted-foreground">
                  {r.key}
                </span>
                <Badge variant="secondary">v{r.version}</Badge>
                {r.workspace_required && (
                  <Badge variant="outline">需工作区</Badge>
                )}
                {r.valid ? (
                  <Badge variant="outline">校验通过</Badge>
                ) : (
                  <Badge
                    data-testid={`route-invalid-${r.key}`}
                    variant="destructive"
                  >
                    校验失败
                  </Badge>
                )}
              </div>

              {!r.valid && (
                <div
                  data-testid={`route-error-${r.key}`}
                  className="mt-3 rounded-md border border-destructive/40 bg-destructive/10 p-3 text-sm text-destructive"
                >
                  <span className="font-semibold">{r.error_code}</span>
                  {r.error_detail && <span>：{r.error_detail}</span>}
                </div>
              )}

              <div
                data-testid={`route-steps-${r.key}`}
                className="mt-3 flex flex-wrap items-center gap-1.5"
              >
                {r.steps.map((s, i) => (
                  <div key={`${s.id}-${i}`} className="flex items-center gap-1.5">
                    <span
                      data-testid="route-step"
                      className="rounded-md border border-border px-2 py-1 text-xs"
                    >
                      {s.id}
                      <span className="ml-1 text-muted-foreground">
                        {roleLabel(s)}
                      </span>
                    </span>
                    {i < r.steps.length - 1 && (
                      <span className="text-xs text-muted-foreground">→</span>
                    )}
                  </div>
                ))}
              </div>
            </Card>
          ))}
        </div>
      </ScrollArea>
    </div>
  )
}
