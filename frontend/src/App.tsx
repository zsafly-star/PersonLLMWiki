import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { PagePlaceholder, Shell } from '@/components/shell'
import ArticlePage from '@/pages/article'
import WikiPage from '@/pages/wiki'

export default function App() {
  return (
    <BrowserRouter basename="/app">
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<Navigate to="/article" replace />} />
          <Route path="article" element={<ArticlePage />} />
          <Route path="picture" element={<PagePlaceholder title="图片" />} />
          <Route path="wiki" element={<WikiPage />} />
          <Route path="roles" element={<PagePlaceholder title="角色" />} />
          <Route path="todo" element={<PagePlaceholder title="待办（需求）" />} />
          <Route path="scheduler" element={<PagePlaceholder title="定时任务" />} />
          <Route path="settings" element={<PagePlaceholder title="设置" />} />
          <Route path="*" element={<PagePlaceholder title="页面不存在" />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
