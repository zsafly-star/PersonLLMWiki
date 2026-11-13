import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { PagePlaceholder, Shell } from '@/components/shell'
import { DEFAULT_PATH, PAGES } from '@/registry'

export default function App() {
  return (
    <BrowserRouter basename="/app">
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<Navigate to={`/${DEFAULT_PATH}`} replace />} />
          {PAGES.map((p) => (
            <Route key={p.path} path={p.path} element={p.element} />
          ))}
          <Route path="*" element={<PagePlaceholder title="页面不存在" />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
