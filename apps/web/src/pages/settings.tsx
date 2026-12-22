import { useCallback, useEffect, useState } from 'react'
import { Pencil, Plug, Plus, Trash2 } from 'lucide-react'
import {
  createLlmConfig,
  deleteLlmConfig,
  fetchEmbeddingConfig,
  fetchLlmConfigs,
  fetchLlmProviders,
  fetchPath,
  fetchVersion,
  saveEmbeddingConfig,
  savePath,
  testEmbedding,
  testLlmConfig,
  updateLlmConfig,
  type EmbeddingConfig,
  type LlmConfig,
  type LlmProviders,
  type PathInfo,
  type VersionInfo,
} from '@/lib/api'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'

// v1.7.0 R5a · 设置页（settings.html 等价）：版本与路径（资源路径可编辑）/ LLM 配置（增改删测）/ 向量（读存测）。
// v2.1：DSH 管理区块移除（DSH 由 bootstrap auto_start 自拉起，状态见壳顶服务灯）；
// 在线升级 / 静默安装器 / DSH 插件安装仍无入口。

interface LlmFormState {
  provider: string
  name: string
  api_key: string
  base_url: string
  model: string
  is_active: boolean
}

const EMPTY_LLM: LlmFormState = {
  provider: '',
  name: '',
  api_key: '',
  base_url: '',
  model: '',
  is_active: true,
}

export default function SettingsPage() {
  const [version, setVersion] = useState<VersionInfo | null>(null)
  const [path, setPath] = useState<PathInfo | null>(null)
  const [pathInput, setPathInput] = useState('')
  const [savingPath, setSavingPath] = useState(false)
  const [pathMsg, setPathMsg] = useState<string | null>(null)
  const [pathError, setPathError] = useState<string | null>(null)

  const [providers, setProviders] = useState<LlmProviders | null>(null)
  const [llmConfigs, setLlmConfigs] = useState<LlmConfig[]>([])
  const [llmError, setLlmError] = useState<string | null>(null)
  const [llmDialogOpen, setLlmDialogOpen] = useState(false)
  const [editing, setEditing] = useState<LlmConfig | null>(null)
  const [llmForm, setLlmForm] = useState<LlmFormState>(EMPTY_LLM)
  const [llmTestResults, setLlmTestResults] = useState<Record<number, string>>({})

  const [embedding, setEmbedding] = useState<EmbeddingConfig | null>(null)
  const [embedForm, setEmbedForm] = useState({ base_url: '', model: '', api_key: '' })
  const [embedMsg, setEmbedMsg] = useState<string | null>(null)
  const [embedResult, setEmbedResult] = useState<string | null>(null)

  useEffect(() => {
    void (async () => {
      try {
        setVersion(await fetchVersion())
      } catch {
        /* 区块独立失败不影响其它区块 */
      }
      try {
        const p = await fetchPath()
        setPath(p)
        setPathInput(p.saved_resource_path || p.resource_path)
      } catch {
        /* ignore */
      }
      try {
        setProviders(await fetchLlmProviders())
      } catch {
        /* ignore */
      }
      try {
        setLlmConfigs(await fetchLlmConfigs())
      } catch {
        /* ignore */
      }
      try {
        const ec = await fetchEmbeddingConfig()
        setEmbedding(ec)
        if (ec) setEmbedForm({ base_url: ec.base_url, model: ec.model, api_key: '' })
      } catch {
        /* ignore */
      }
    })()
  }, [])

  const saveResourcePath = async () => {
    const v = pathInput.trim()
    if (!v) {
      setPathError('路径不能为空')
      setPathMsg(null)
      return
    }
    setSavingPath(true)
    setPathMsg(null)
    setPathError(null)
    try {
      const res = await savePath({ resource_path: v })
      const p = await fetchPath()
      setPath(p)
      setPathInput(p.saved_resource_path || p.resource_path)
      setPathMsg(
        res.restart_required
          ? '路径已保存；请重启应用生效（重启后使用新目录的数据库 / 配置 / MCP / 技能，旧目录数据不会自动搬迁或删除）'
          : '路径已保存',
      )
    } catch (e) {
      setPathError(e instanceof Error ? e.message : '保存失败')
    } finally {
      setSavingPath(false)
    }
  }

  const reloadLlm = useCallback(async () => {
    try {
      setLlmConfigs(await fetchLlmConfigs())
      setLlmError(null)
    } catch (e) {
      setLlmError(e instanceof Error ? e.message : String(e))
    }
  }, [])

  function openCreate() {
    setEditing(null)
    setLlmForm({ ...EMPTY_LLM, provider: providers?.providers?.[0] ?? '' })
    setLlmDialogOpen(true)
  }

  function openEdit(c: LlmConfig) {
    setEditing(c)
    setLlmForm({
      provider: c.provider,
      name: c.name,
      api_key: '', // 空串 = 不改（后端 to_dict 已脱敏，避免把掩码写回）
      base_url: c.base_url,
      model: c.model,
      is_active: c.is_active,
    })
    setLlmDialogOpen(true)
  }

  async function submitLlm() {
    try {
      if (editing) {
        const body: Partial<LlmFormState> = {
          provider: llmForm.provider,
          name: llmForm.name,
          base_url: llmForm.base_url,
          model: llmForm.model,
          is_active: llmForm.is_active,
        }
        if (llmForm.api_key) body.api_key = llmForm.api_key
        await updateLlmConfig(editing.id, body)
      } else {
        await createLlmConfig({
          provider: llmForm.provider,
          name: llmForm.name,
          api_key: llmForm.api_key,
          base_url: llmForm.base_url,
          model: llmForm.model,
          is_active: llmForm.is_active,
        })
      }
      setLlmDialogOpen(false)
      await reloadLlm()
    } catch (e) {
      setLlmError(e instanceof Error ? e.message : String(e))
    }
  }

  async function removeLlm(id: number) {
    try {
      await deleteLlmConfig(id)
      await reloadLlm()
    } catch (e) {
      setLlmError(e instanceof Error ? e.message : String(e))
    }
  }

  async function runLlmTest(id: number) {
    setLlmTestResults((m) => ({ ...m, [id]: '测试中…' }))
    try {
      const r = await testLlmConfig(id)
      setLlmTestResults((m) => ({ ...m, [id]: r.success ? `成功：${r.message}` : `失败：${r.message}` }))
    } catch (e) {
      setLlmTestResults((m) => ({ ...m, [id]: e instanceof Error ? e.message : String(e) }))
    }
  }

  async function saveEmbed() {
    try {
      const saved = await saveEmbeddingConfig({
        api_key: embedForm.api_key,
        base_url: embedForm.base_url,
        model: embedForm.model,
        is_active: true,
      })
      setEmbedding(saved)
      setEmbedForm({ base_url: saved.base_url, model: saved.model, api_key: '' })
      setEmbedMsg('已保存')
    } catch (e) {
      setEmbedMsg(e instanceof Error ? e.message : String(e))
    }
  }

  async function runEmbedTest() {
    setEmbedResult('测试中…')
    try {
      const r = await testEmbedding()
      setEmbedResult(r.success ? `成功：${r.message}` : `失败：${r.message}`)
    } catch (e) {
      setEmbedResult(e instanceof Error ? e.message : String(e))
    }
  }

  // 按钮可用性由 DSH 状态机推导：只有「已安装且未运行」才能启动，「运行中」才能停止/打开页面，
  // 「启动中」可停止（取消首次初始化），未安装/版本过低三按钮全灰。

  return (
    <div className="h-full overflow-y-auto p-4">
      <div className="mx-auto max-w-3xl space-y-4">
        <h1 className="text-xl font-semibold">设置</h1>

        {/* ① 版本与路径（资源路径可编辑） */}
        <Card>
          <CardHeader>
            <CardTitle>版本与路径</CardTitle>
            <CardDescription>当前运行环境信息（资源路径可编辑）</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            <div className="flex items-center gap-2">
              <span className="w-24 shrink-0 text-muted-foreground">版本号</span>
              <span data-testid="settings-version" className="font-medium">
                {version?.current ?? '—'}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <span className="w-24 shrink-0 text-muted-foreground">运行模式</span>
              <span data-testid="settings-mode" className="font-medium">
                {version?.mode ?? '—'}
              </span>
            </div>
            <div className="flex items-center gap-2">
              <span className="w-24 shrink-0 text-muted-foreground">Python</span>
              <span data-testid="settings-python" className="font-medium">
                {version?.python_version ?? '—'}
              </span>
            </div>
            <div className="flex items-start gap-2">
              <span className="w-24 shrink-0 text-muted-foreground">资源路径</span>
              <div className="flex-1 space-y-1">
                <div className="flex items-center gap-2">
                  <Input
                    data-testid="settings-path-resource"
                    value={pathInput}
                    onChange={(e) => setPathInput(e.target.value)}
                    placeholder="输入资源目录绝对路径"
                    className="flex-1 font-mono text-xs"
                  />
                  <Button
                    size="sm"
                    data-testid="settings-path-save"
                    disabled={savingPath || !pathInput.trim()}
                    onClick={saveResourcePath}
                  >
                    {savingPath ? '保存中…' : '保存'}
                  </Button>
                </div>
                {path?.restart_required && !pathMsg && (
                  <p className="text-xs text-amber-600">
                    已保存新路径，重启应用后生效：{path.saved_resource_path}
                  </p>
                )}
                {pathMsg && (
                  <p data-testid="settings-path-msg" className="text-xs text-muted-foreground">
                    {pathMsg}
                  </p>
                )}
                {pathError && (
                  <p data-testid="settings-path-error" className="text-xs text-destructive">
                    {pathError}
                  </p>
                )}
              </div>
            </div>
            <div className="flex items-start gap-2">
              <span className="w-24 shrink-0 text-muted-foreground">数据目录</span>
              <span data-testid="settings-path-data" className="break-all font-medium">
                {path?.data_dir || '—'}
              </span>
            </div>
            <div className="flex items-start gap-2">
              <span className="w-24 shrink-0 text-muted-foreground">实例路径</span>
              <span data-testid="settings-path-instance" className="break-all font-medium">
                {path?.instance_path || '—'}
              </span>
            </div>
          </CardContent>
        </Card>

        {/* ② LLM 配置 */}
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <div>
                <CardTitle>LLM 配置</CardTitle>
                <CardDescription>对话模型供应商配置</CardDescription>
              </div>
              <Button
                size="sm"
                data-testid="settings-llm-add"
                disabled={!providers}
                onClick={openCreate}
              >
                <Plus className="size-4" />
                新建
              </Button>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            {llmError && (
              <p data-testid="settings-llm-error" className="text-sm text-destructive">
                {llmError}
              </p>
            )}
            {llmConfigs.length === 0 ? (
              <p className="text-sm text-muted-foreground">暂无 LLM 配置</p>
            ) : (
              <div data-testid="settings-llm-list" className="space-y-2">
                {llmConfigs.map((c) => (
                  <div
                    key={c.id}
                    data-testid={`settings-llm-item-${c.id}`}
                    className="rounded-lg border border-border p-3"
                  >
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{c.name || c.provider}</span>
                      <Badge variant={c.is_active ? 'default' : 'secondary'}>
                        {c.is_active ? '启用' : '停用'}
                      </Badge>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {c.provider} · {c.model || '未填模型'}
                    </p>
                    <div className="mt-2 flex gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid={`settings-llm-test-${c.id}`}
                        onClick={() => void runLlmTest(c.id)}
                      >
                        <Plug className="size-3.5" />
                        测试
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid={`settings-llm-edit-${c.id}`}
                        onClick={() => openEdit(c)}
                      >
                        <Pencil className="size-3.5" />
                        编辑
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        data-testid={`settings-llm-delete-${c.id}`}
                        onClick={() => void removeLlm(c.id)}
                      >
                        <Trash2 className="size-3.5" />
                        删除
                      </Button>
                    </div>
                    {llmTestResults[c.id] && (
                      <p
                        data-testid={`settings-llm-test-result-${c.id}`}
                        className="mt-2 text-xs text-muted-foreground"
                      >
                        {llmTestResults[c.id]}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        {/* ③ 向量（embedding） */}
        <Card>
          <CardHeader>
            <CardTitle>向量（Embedding）</CardTitle>
            <CardDescription>用于知识库向量化的 embedding API 配置</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex items-center gap-2">
              <Badge variant={embedding ? 'default' : 'secondary'}>
                {embedding ? '已配置' : '未配置'}
              </Badge>
              {embedding && (
                <span data-testid="settings-embedding-model-current" className="text-xs text-muted-foreground">
                  {embedding.model}
                </span>
              )}
            </div>
            <div className="grid gap-3">
              <div className="space-y-1">
                <span className="text-sm">Base URL</span>
                <Input
                  data-testid="settings-embedding-base-url"
                  value={embedForm.base_url}
                  onChange={(e) => setEmbedForm((f) => ({ ...f, base_url: e.target.value }))}
                  placeholder="https://api.openai.com/v1"
                />
              </div>
              <div className="space-y-1">
                <span className="text-sm">模型</span>
                <Input
                  data-testid="settings-embedding-model"
                  value={embedForm.model}
                  onChange={(e) => setEmbedForm((f) => ({ ...f, model: e.target.value }))}
                  placeholder="text-embedding-3-small"
                />
              </div>
              <div className="space-y-1">
                <span className="text-sm">API Key（留空表示不改）</span>
                <Input
                  data-testid="settings-embedding-api-key"
                  value={embedForm.api_key}
                  onChange={(e) => setEmbedForm((f) => ({ ...f, api_key: e.target.value }))}
                  placeholder="sk-…"
                />
              </div>
            </div>
            <div className="flex gap-2">
              <Button size="sm" data-testid="settings-embedding-save" onClick={() => void saveEmbed()}>
                保存
              </Button>
              <Button
                size="sm"
                variant="outline"
                data-testid="settings-embedding-test"
                onClick={() => void runEmbedTest()}
              >
                <Plug className="size-3.5" />
                测试
              </Button>
            </div>
            {embedMsg && (
              <p data-testid="settings-embedding-msg" className="text-xs text-muted-foreground">
                {embedMsg}
              </p>
            )}
            {embedResult && (
              <p data-testid="settings-embedding-result" className="text-xs text-muted-foreground">
                {embedResult}
              </p>
            )}
          </CardContent>
        </Card>
      </div>

      {/* LLM 新建/编辑对话框 */}
      <Dialog open={llmDialogOpen} onOpenChange={setLlmDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{editing ? '编辑 LLM 配置' : '新建 LLM 配置'}</DialogTitle>
            <DialogDescription>API Key 留空表示不修改</DialogDescription>
          </DialogHeader>
          <div className="grid gap-3">
            <div className="space-y-1">
              <span className="text-sm">供应商</span>
              <Select
                value={llmForm.provider}
                onValueChange={(v) => setLlmForm((f) => ({ ...f, provider: v }))}
              >
                <SelectTrigger data-testid="settings-llm-form-provider">
                  <SelectValue placeholder="选择供应商" />
                </SelectTrigger>
                <SelectContent>
                  {(providers?.providers ?? []).map((p) => (
                    <SelectItem key={p} value={p}>
                      {p}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1">
              <span className="text-sm">名称</span>
              <Input
                data-testid="settings-llm-form-name"
                value={llmForm.name}
                onChange={(e) => setLlmForm((f) => ({ ...f, name: e.target.value }))}
                placeholder="我的 OpenAI 配置"
              />
            </div>
            <div className="space-y-1">
              <span className="text-sm">API Key（留空表示不改）</span>
              <Input
                data-testid="settings-llm-form-api-key"
                value={llmForm.api_key}
                onChange={(e) => setLlmForm((f) => ({ ...f, api_key: e.target.value }))}
                placeholder="sk-…"
              />
            </div>
            <div className="space-y-1">
              <span className="text-sm">Base URL</span>
              <Input
                data-testid="settings-llm-form-base-url"
                value={llmForm.base_url}
                onChange={(e) => setLlmForm((f) => ({ ...f, base_url: e.target.value }))}
                placeholder="https://api.openai.com/v1"
              />
            </div>
            <div className="space-y-1">
              <span className="text-sm">模型</span>
              <Input
                data-testid="settings-llm-form-model"
                value={llmForm.model}
                onChange={(e) => setLlmForm((f) => ({ ...f, model: e.target.value }))}
                placeholder="gpt-4o-mini"
              />
            </div>
            <div className="space-y-1">
              <span className="text-sm">启用状态</span>
              <Select
                value={llmForm.is_active ? 'true' : 'false'}
                onValueChange={(v) => setLlmForm((f) => ({ ...f, is_active: v === 'true' }))}
              >
                <SelectTrigger data-testid="settings-llm-form-active">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="true">启用</SelectItem>
                  <SelectItem value="false">停用</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
          <DialogFooter>
            <Button
              data-testid="settings-llm-form-submit"
              disabled={!llmForm.provider}
              onClick={() => void submitLlm()}
            >
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
