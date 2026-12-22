// 左栏行样式的唯一真源（v1.10.1）。
//
// 为什么要有这个文件：34px 行高 + 12px/级缩进 + 选中态以前在文章页、图片页、
// 知识库各写一遍，改一次视觉要改三处。现在树和扁平列表都从这里取。
//
// 约定：**页面不许再自己写 h-[34px]**（`npm run check:layers` 会拦）。
export const ROW_HEIGHT_CLASS = 'h-[34px]'

/** 树每下一层的缩进（px），与 DSH 工作区侧栏对齐 */
export const TREE_INDENT_PX = 12

export const ROW_HOVER_CLASS = 'hover:bg-accent'
export const ROW_IDLE_CLASS = 'text-foreground'

/** 选中：树行和列表行共用；hover 也钉住，免得鼠标划过选中行时变灰 */
export const ROW_SELECTED_CLASS = 'bg-primary text-primary-foreground'
export const ROW_SELECTED_HOVER_CLASS =
  'hover:bg-primary hover:text-primary-foreground'

export function rowShellClass(selected: boolean): string {
  return [
    'flex',
    ROW_HEIGHT_CLASS,
    'items-center rounded-md',
    selected ? `${ROW_SELECTED_CLASS} ${ROW_SELECTED_HOVER_CLASS}` : ROW_HOVER_CLASS,
  ].join(' ')
}

// ── 卡片墙（v1.12.1 定稿，v1.15.0 收进 tokens）──────────────────────────
//
// 为什么要有：产物 / MCP / Skill / 接入 四页的卡片墙以前各写一份栅格与卡片类名，
// 每加一页就漂一次（接入页就漂成了 min-h 而不是 16:9）。
// 约定：**页面不许再手写 `aspect-[`**（`npm run check:layers` 的 R6 会拦）。

/** 卡片墙栅格：按可用宽度自动定列数（每列最小 19rem），卡片宽度稳定在 300–400px，
    高分辨率屏不会被固定 4 列拉成巨卡；同一行卡片默认拉伸等高 */
export const CARD_GRID_CLASS =
  'grid min-h-0 flex-1 auto-rows-min grid-cols-1 gap-4 overflow-y-auto pr-1 sm:grid-cols-[repeat(auto-fill,minmax(19rem,1fr))]'

/** 卡片墙里卡片的最小高度与内距：高度随内容生长（min-h 兜底统一观感），
    不再钉死 16:9 —— 宽屏下会留大片空白，窄卡还会裁掉内容 */
export const CARD_RATIO_CLASS = 'flex min-h-44 flex-col gap-2 p-4'
