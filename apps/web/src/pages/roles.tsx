import { useEffect, useState } from 'react'
import { fetchRoles, type RoleItem } from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Card } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'

export default function RolesPage() {
  const [roles, setRoles] = useState<RoleItem[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchRoles()
      .then((r) => {
        if (!cancelled) setRoles(r)
      })
      .catch(() => {
        if (!cancelled) setError('加载角色失败')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <div className="text-sm text-muted-foreground">
        角色来自随工单服务（traveler-svc），本页只读。
      </div>

      {loading ? (
        <p className="p-6 text-sm text-muted-foreground">加载中…</p>
      ) : error ? (
        <p className="p-6 text-sm text-destructive">{error}</p>
      ) : roles.length === 0 ? (
        <div className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground">
          暂无角色
        </div>
      ) : (
        <ScrollArea className="flex-1">
          <div data-testid="roles-list" className="flex flex-col gap-3">
            {roles.map((r) => (
              <Card key={r.id} data-testid={`role-${r.id}`} className="p-4">
                <div className="flex items-center gap-2">
                  <h2 className="text-base font-semibold">{r.name}</h2>
                  <Badge variant="secondary">{r.id}</Badge>
                </div>

                {r.prompt && (
                  <p className="mt-2 line-clamp-3 text-sm text-muted-foreground">
                    {r.prompt}
                  </p>
                )}

                <div className="mt-3 flex flex-wrap gap-x-6 gap-y-2 text-xs text-muted-foreground">
                  <span>
                    <span className="font-medium text-foreground">can_read</span>{' '}
                    {r.can_read.length ? r.can_read.join('、') : '—'}
                  </span>
                  <span>
                    <span className="font-medium text-foreground">can_write</span>{' '}
                    {r.can_write.length ? r.can_write.join('、') : '—'}
                  </span>
                  <span>
                    <span className="font-medium text-foreground">forbidden</span>{' '}
                    {r.forbidden.length ? r.forbidden.join('、') : '—'}
                  </span>
                  <span>
                    <span className="font-medium text-foreground">skills_allowed</span>{' '}
                    {r.skills_allowed.length ? r.skills_allowed.join('、') : '—'}
                  </span>
                </div>
              </Card>
            ))}
          </div>
        </ScrollArea>
      )}
    </div>
  )
}
