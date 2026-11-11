import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { PagePlaceholder, Shell } from '@/components/shell'
import ArticlePage from '@/pages/article'
import ChatPage from '@/pages/chat'
import ChatsPage from '@/pages/chats'
import PicturePage from '@/pages/picture'
import RolesPage from '@/pages/roles'
import RoutesPage from '@/pages/routes'
import RunPage from '@/pages/run'
import SchedulerPage from '@/pages/scheduler'
import SettingsPage from '@/pages/settings'
import TodoPage from '@/pages/todo'
import WikiPage from '@/pages/wiki'

export default function App() {
  return (
    <BrowserRouter basename="/app">
      <Routes>
        <Route element={<Shell />}>
          <Route index element={<Navigate to="/article" replace />} />
          <Route path="article" element={<ArticlePage />} />
          <Route path="picture" element={<PicturePage />} />
          <Route path="wiki" element={<WikiPage />} />
          <Route path="roles" element={<RolesPage />} />
          <Route path="todo" element={<TodoPage />} />
          <Route path="run" element={<RunPage />} />
          <Route path="chat/:chatId" element={<ChatPage />} />
          <Route path="routes" element={<RoutesPage />} />
          <Route path="chats" element={<ChatsPage />} />
          <Route path="scheduler" element={<SchedulerPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<PagePlaceholder title="页面不存在" />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
