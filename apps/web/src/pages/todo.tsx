import { useEffect, useState } from 'react'
import { Check, Circle, Plus, Trash2 } from 'lucide-react'
import { cn } from '@/lib/utils'
import {
  clearDoneTodos,
  createTodo,
  deleteTodo,
  fetchDemands,
  fetchTodos,
  updateTodo,
  type DemandItem,
  type TodoItem,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

const STATUS_LABEL: Record<string, string> = {
  inbox: '收集箱',
  todo: '待办',
  doing: '进行中',
  done: '已完成',
  cancelled: '已取消',
}

export default function TodoPage() {
  const [tab, setTab] = useState<'todo' | 'demands'>('todo')

  const [todos, setTodos] = useState<TodoItem[]>([])
  const [todosLoading, setTodosLoading] = useState(true)
  const [todosError, setTodosError] = useState<string | null>(null)
  const [newTitle, setNewTitle] = useState('')

  const [demands, setDemands] = useState<DemandItem[]>([])
  const [demandsLoading, setDemandsLoading] = useState(true)
  const [demandsError, setDemandsError] = useState<string | null>(null)

  async function refreshTodos() {
    setTodosLoading(true)
    setTodosError(null)
    try {
      setTodos(await fetchTodos())
    } catch {
      setTodosError('加载待办失败')
    } finally {
      setTodosLoading(false)
    }
  }

  useEffect(() => {
    refreshTodos()
  }, [])

  useEffect(() => {
    if (tab !== 'demands') return
    setDemandsLoading(true)
    setDemandsError(null)
    fetchDemands()
      .then((d) => setDemands(d))
      .catch(() => setDemandsError('加载需求失败'))
      .finally(() => setDemandsLoading(false))
  }, [tab])

  async function handleAdd() {
    const title = newTitle.trim()
    if (!title) return
    await createTodo(title)
    setNewTitle('')
    await refreshTodos()
  }

  async function handleToggle(t: TodoItem) {
    await updateTodo(t.id, { done: !t.done })
    await refreshTodos()
  }

  async function handleDelete(id: number) {
    await deleteTodo(id)
    await refreshTodos()
  }

  async function handleClearDone() {
    await clearDoneTodos()
    await refreshTodos()
  }

  return (
    <div className="flex h-full w-full flex-col gap-4 p-4">
      <Tabs
        value={tab}
        onValueChange={(v) => setTab(v as 'todo' | 'demands')}
        className="flex min-h-0 flex-1 flex-col"
      >
        <TabsList className="self-start">
          <TabsTrigger value="todo" data-testid="todo-tab-todo">
            待办
          </TabsTrigger>
          <TabsTrigger value="demands" data-testid="todo-tab-demands">
            需求
          </TabsTrigger>
        </TabsList>

        <TabsContent value="todo" className="min-h-0 flex-1 overflow-hidden">
          <div className="flex h-full flex-col gap-3">
            <div className="flex gap-2">
              <Input
                data-testid="todo-new-input"
                placeholder="新增待办…"
                value={newTitle}
                onChange={(e) => setNewTitle(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') handleAdd()
                }}
              />
              <Button data-testid="todo-add" onClick={handleAdd}>
                <Plus className="size-4" aria-hidden />
                新增
              </Button>
              <Button
                data-testid="todo-clear-done"
                variant="outline"
                onClick={handleClearDone}
              >
                清理已完成
              </Button>
            </div>

            {todosLoading ? (
              <p className="p-6 text-sm text-muted-foreground">加载中…</p>
            ) : todosError ? (
              <p className="p-6 text-sm text-destructive">{todosError}</p>
            ) : todos.length === 0 ? (
              <div className="flex flex-1 items-center justify-center p-6 text-sm text-muted-foreground">
                暂无待办
              </div>
            ) : (
              <ScrollArea className="flex-1">
                <div data-testid="todo-list" className="flex flex-col gap-2">
                  {todos.map((t) => (
                    <Card
                      key={t.id}
                      data-testid={`todo-${t.title}`}
                      className="flex items-center gap-3 p-3"
                    >
                      <Button
                        variant="ghost"
                        size="icon"
                        data-testid={`todo-toggle-${t.title}`}
                        className="shrink-0"
                        aria-label={t.done ? '取消完成' : '标记完成'}
                        onClick={() => handleToggle(t)}
                      >
                        {t.done ? (
                          <Check className="size-5 text-primary" aria-hidden />
                        ) : (
                          <Circle className="size-5 text-muted-foreground" aria-hidden />
                        )}
                      </Button>
                      <span
                        className={cn(
                          'min-w-0 flex-1 truncate text-sm',
                          t.done && 'text-muted-foreground line-through'
                        )}
                      >
                        {t.title}
                      </span>
                      <Badge variant="secondary">
                        {STATUS_LABEL[t.status] ?? t.status}
                      </Badge>
                      <Button
                        variant="ghost"
                        size="icon"
                        data-testid={`todo-delete-${t.title}`}
                        className="shrink-0 text-muted-foreground"
                        aria-label="删除"
                        onClick={() => handleDelete(t.id)}
                      >
                        <Trash2 className="size-4" aria-hidden />
                      </Button>
                    </Card>
                  ))}
                </div>
              </ScrollArea>
            )}
          </div>
        </TabsContent>

        <TabsContent value="demands" className="min-h-0 flex-1 overflow-hidden">
          {demandsLoading ? (
            <p className="p-6 text-sm text-muted-foreground">加载中…</p>
          ) : demandsError ? (
            <p className="p-6 text-sm text-destructive">{demandsError}</p>
          ) : demands.length === 0 ? (
            <div className="flex h-full items-center justify-center p-6 text-sm text-muted-foreground">
              暂无需求
            </div>
          ) : (
            <ScrollArea className="h-full">
              <div data-testid="demands-list" className="flex flex-col gap-2">
                {demands.map((d) => (
                  <Card key={d.id} className="p-4">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium">{d.title}</span>
                      <Badge variant="secondary">{d.id}</Badge>
                      <Badge variant="outline">{d.status}</Badge>
                    </div>
                    {d.body && (
                      <p className="mt-2 line-clamp-2 text-sm text-muted-foreground">
                        {d.body}
                      </p>
                    )}
                  </Card>
                ))}
              </div>
            </ScrollArea>
          )}
        </TabsContent>
      </Tabs>
    </div>
  )
}
