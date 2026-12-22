// Markdown 编辑器（CodeMirror 6，v1.10.0 P2）
//
// 为什么是 CM6 而不是 ProseMirror/TipTap：`.md` 是唯一真源，编辑器里放的必须是文本本身，
// 不能编辑时变成 HTML 再回写（见 task/v1.10.0.md D5）。
// 这里只做「文本 + 高亮 + 快捷键」，不做工具栏；预览仍走服务端渲染（D6/D2）。
import { useEffect, useRef } from 'react'
import { EditorState } from '@codemirror/state'
import {
  EditorView,
  drawSelection,
  highlightActiveLine,
  keymap,
  lineNumbers,
  placeholder,
} from '@codemirror/view'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { bracketMatching, HighlightStyle, syntaxHighlighting } from '@codemirror/language'
import { markdown, markdownLanguage } from '@codemirror/lang-markdown'
import { tags } from '@lezer/highlight'
import { cn } from '@/lib/utils'

const mdHighlight = HighlightStyle.define([
  { tag: tags.heading1, fontSize: '1.3em', fontWeight: '700' },
  { tag: tags.heading2, fontSize: '1.18em', fontWeight: '700' },
  { tag: tags.heading3, fontWeight: '700' },
  { tag: [tags.heading4, tags.heading5, tags.heading6], fontWeight: '600' },
  { tag: tags.strong, fontWeight: '700' },
  { tag: tags.emphasis, fontStyle: 'italic' },
  { tag: [tags.monospace, tags.processingInstruction], color: 'var(--primary)' },
  { tag: [tags.link, tags.url], color: 'var(--primary)', textDecoration: 'underline' },
  { tag: tags.quote, color: 'var(--muted-foreground)', fontStyle: 'italic' },
  { tag: tags.list, color: 'var(--muted-foreground)' },
  { tag: tags.strikethrough, textDecoration: 'line-through' },
])

const editorTheme = EditorView.theme({
  '&': {
    height: '100%',
    fontSize: '13px',
    color: 'var(--foreground)',
    backgroundColor: 'transparent',
  },
  '&.cm-focused': { outline: 'none' },
  '.cm-scroller': {
    fontFamily:
      'ui-monospace, SFMono-Regular, "Cascadia Mono", Consolas, "Liberation Mono", monospace',
    lineHeight: '1.7',
    overflow: 'auto',
  },
  '.cm-content': { padding: '12px 0', caretColor: 'var(--foreground)' },
  '.cm-line': { padding: '0 12px' },
  '.cm-gutters': {
    backgroundColor: 'transparent',
    color: 'var(--muted-foreground)',
    border: 'none',
  },
  '.cm-activeLine': { backgroundColor: 'color-mix(in oklab, var(--primary) 6%, transparent)' },
  '.cm-activeLineGutter': { backgroundColor: 'transparent', color: 'var(--foreground)' },
  '.cm-placeholder': { color: 'var(--muted-foreground)' },
  '.cm-selectionBackground, &.cm-focused .cm-selectionBackground, ::selection': {
    backgroundColor: 'color-mix(in oklab, var(--primary) 22%, transparent)',
  },
})

export default function MarkdownEditor({
  value,
  onChange,
  onSave,
  testId,
  className,
  placeholderText = '用 Markdown 写正文…',
}: {
  value: string
  onChange: (next: string) => void
  onSave: () => void
  testId?: string
  className?: string
  placeholderText?: string
}) {
  const hostRef = useRef<HTMLDivElement>(null)
  const viewRef = useRef<EditorView | null>(null)

  // 回调放进 ref：编辑器只创建一次，不能因为父组件重渲染而重建（会丢光标与撤销栈）
  const onChangeRef = useRef(onChange)
  const onSaveRef = useRef(onSave)
  onChangeRef.current = onChange
  onSaveRef.current = onSave

  useEffect(() => {
    const host = hostRef.current
    if (!host) return

    const view = new EditorView({
      parent: host,
      state: EditorState.create({
        doc: value,
        extensions: [
          lineNumbers(),
          highlightActiveLine(),
          drawSelection(),
          bracketMatching(),
          history(),
          EditorView.lineWrapping,
          markdown({ base: markdownLanguage }),
          syntaxHighlighting(mdHighlight),
          placeholder(placeholderText),
          keymap.of([
            {
              key: 'Mod-s',
              preventDefault: true,
              run: () => {
                onSaveRef.current()
                return true
              },
            },
            ...defaultKeymap,
            ...historyKeymap,
            indentWithTab,
          ]),
          EditorView.updateListener.of((u) => {
            if (u.docChanged) onChangeRef.current(u.state.doc.toString())
          }),
          editorTheme,
        ],
      }),
    })

    // e2e 契约（task/v1.10.0.md D7）：testid 落在 contenteditable 上，
    // 这样 `pressSequentially` / `keyboard.type` 能直接命中，而不是打在外层容器上。
    if (testId) view.contentDOM.setAttribute('data-testid', testId)
    view.contentDOM.setAttribute('aria-label', 'Markdown 正文')

    viewRef.current = view
    return () => {
      view.destroy()
      viewRef.current = null
    }
    // 只在挂载时建；value 的后续变化由下面的同步 effect 负责
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 外部改值（切文章、放弃修改后重开）同步进编辑器
  useEffect(() => {
    const view = viewRef.current
    if (!view) return
    const current = view.state.doc.toString()
    if (current !== value) {
      view.dispatch({
        changes: { from: 0, to: view.state.doc.length, insert: value },
      })
    }
  }, [value])

  return (
    <div
      ref={hostRef}
      className={cn(
        'min-h-0 flex-1 overflow-hidden rounded-md border border-border bg-background',
        className
      )}
    />
  )
}
