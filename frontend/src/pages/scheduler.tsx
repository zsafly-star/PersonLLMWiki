import { useEffect, useState } from 'react'
import { Clock, Power } from 'lucide-react'
import {
  fetchAutomationTasks,
  toggleAutomationTask,
  type AutomationTask,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ScrollArea } from '@/components/ui/scroll-area'

export default function SchedulerPage() {
  const [tasks, setTasks] = useState<AutomationTask[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  async function refresh() {
    setLoading(true)
    setError(null)
    try {
      setTasks(await fetchAutomationTasks())
    } catch {
      setError('加载定时任务失败')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    refresh()
  }, [])

  async function handleToggle(id: number) {
    await toggleAutomationTask(id)
    await refresh()
  }

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <div className="text-sm text-muted-foreground">
        定时任务列表；本页仅支持启停，不做「立即运行」。
      </div>

      {loading ? (
        <p className="p-6 text-sm text-muted-foreground">加载中…</p>
      ) : error ? (
        <p className="p-6 text-sm text-destructive">{error}</p>
      ) : tasks.length === 0 ? (
        <div className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground">
          暂无定时任务
        </div>
      ) : (
        <ScrollArea className="flex-1">
          <div data-testid="scheduler-list" className="flex flex-col gap-3">
            {tasks.map((t) => (
              <Card
                key={t.id}
                data-testid={`task-${t.name}`}
                className="flex items-center gap-4 p-4"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <Clock className="size-4 text-muted-foreground" aria-hidden />
                    <span className="truncate text-sm font-medium">{t.name}</span>
                    {t.is_active ? (
                      <Badge data-testid={`task-active-${t.name}`}>启用</Badge>
                    ) : (
                      <Badge variant="outline" data-testid={`task-active-${t.name}`}>
                        停用
                      </Badge>
                    )}
                  </div>
                  <p className="mt-1 truncate text-xs text-muted-foreground">
                    {t.prompt}
                  </p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    cron：{t.cron_expression}
                  </p>
                </div>
                <Button
                  variant={t.is_active ? 'outline' : 'default'}
                  size="sm"
                  data-testid={`task-toggle-${t.name}`}
                  className="shrink-0"
                  onClick={() => handleToggle(t.id)}
                >
                  <Power className="size-4" aria-hidden />
                  {t.is_active ? '停用' : '启用'}
                </Button>
              </Card>
            ))}
          </div>
        </ScrollArea>
      )}
    </div>
  )
}
