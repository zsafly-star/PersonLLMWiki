// 把一段 Markdown 交给服务端渲染后注入（v1.10.0 P1）
//
// 用在没有现成 HTML 的地方（如知识库详情：接口只返回 Markdown）。
// 文章页有 `content` HTML，直接用，不必经过这里。
import { useEffect, useState } from 'react'
import { cn } from '@/lib/utils'
import { renderMd } from '@/lib/mdRender'

export default function ServerMarkdown({
  text,
  className,
  testId,
}: {
  text: string
  className?: string
  testId?: string
}) {
  const [html, setHtml] = useState('')

  useEffect(() => {
    let alive = true
    renderMd(text).then((h) => {
      if (alive) setHtml(h)
    })
    return () => {
      alive = false
    }
  }, [text])

  return (
    // 用 <article> 而不是 <div>：知识库两处的既有 e2e 断言按 `article` 取正文
    // （r2b A6 / wiki A3），换标签等于改契约，没必要。
    <article
      data-testid={testId}
      className={cn('md-body prose prose-neutral max-w-none', className)}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  )
}
