// 导航行（v1.10.1 P4）：rail 菜单项、底栏项共用。
//
// 导航层和列表层是两种语义（路由跳转 vs 选中项），但行高与悬停/选中视觉是同一套，
// 所以只共享类名，不强行做成一个组件——NavLink 需要 className 回调。
import { cn } from '@/lib/utils'
import { ROW_HEIGHT_CLASS, ROW_SELECTED_CLASS } from './tokens'

export function navRowClass(active: boolean, extra?: string): string {
  return cn(
    'flex items-center rounded-lg px-3 font-medium transition-colors',
    ROW_HEIGHT_CLASS,
    active
      ? `${ROW_SELECTED_CLASS} hover:bg-primary hover:text-primary-foreground`
      : 'text-muted-foreground hover:bg-accent hover:text-accent-foreground',
    extra
  )
}
