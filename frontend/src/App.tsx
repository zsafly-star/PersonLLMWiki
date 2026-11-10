import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { PagePlaceholder, Shell } from '@/components/shell'

export default function App() {
  return (
    <BrowserRouter basename="/app">
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<Navigate to="/wiki" replace />} />
          <Route path="wiki" element={<PagePlaceholder title="知识库" />} />
          <Route path="memory" element={<PagePlaceholder title="记忆" />} />
          <Route path="article" element={<PagePlaceholder title="文章" />} />
          <Route path="picture" element={<PagePlaceholder title="图片" />} />
          <Route path="todo" element={<PagePlaceholder title="待办" />} />
          <Route path="automation" element={<PagePlaceholder title="自动化" />} />
          <Route path="shared" element={<PagePlaceholder title="共享中心" />} />
          <Route path="settings" element={<PagePlaceholder title="设置" />} />
          <Route path="*" element={<PagePlaceholder title="页面不存在" />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
