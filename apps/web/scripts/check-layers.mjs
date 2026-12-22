// 前端分层守卫（v1.10.1）
//
// 只有一条目标：**页面不许自己造轮子，原子层不许反向依赖业务层。**
// 六条规则都是"能失败"的：跑 `npm run check:layers` 有输出即退出码 1。
//
// 例外写法：在违规那一行加注释 `// layer-allow: <规则号>`，并在 PR/记录里写明理由。
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const SRC = fileURLToPath(new URL('../src', import.meta.url))

const RULES = [
  {
    id: 'R1',
    test: (rel) => rel.startsWith('pages' + sep),
    pattern: /h-\[34px\]/g,
    message: '页面里不许写死 34px 行高，用 @/components/composed/tokens',
  },
  {
    id: 'R2',
    test: (rel) => rel.startsWith('components' + sep + 'ui' + sep),
    pattern: /from\s+['"]@\/(lib\/api|pages|components\/composed)/g,
    message: 'ui/ 是 shadcn 原子层，不许 import 业务/组合层',
  },
  {
    id: 'R3',
    test: (rel) => rel.startsWith('pages' + sep),
    pattern: /function\s+TreeItem\s*\(/g,
    message: '页面里不许再定义 TreeItem，用 @/components/composed/FileTree',
  },
  {
    id: 'R4',
    test: (rel) => rel.startsWith('components' + sep + 'composed' + sep),
    pattern: /from\s+['"]@\/(lib\/api|pages)/g,
    message: 'composed/ 只做展示，取数留在页面层',
  },
  {
    id: 'R5',
    test: (rel) => rel.startsWith('pages' + sep),
    pattern: /flex h-full w-full gap-4 p-4/g,
    message: '两栏骨架用 @/components/composed/SplitView，不要手写外壳',
  },
  {
    id: 'R6',
    test: (rel) => rel.startsWith('pages' + sep),
    pattern: /aspect-\[/g,
    message: '卡片比例用 @/components/composed/tokens 的 CARD_RATIO_CLASS，不要手写 aspect-[',
  },
]

function walk(dir) {
  const out = []
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) out.push(...walk(full))
    else if (/\.(ts|tsx)$/.test(name)) out.push(full)
  }
  return out
}

function lineOf(text, index) {
  return text.slice(0, index).split('\n').length
}

const violations = []
for (const file of walk(SRC)) {
  const rel = relative(SRC, file)
  const text = readFileSync(file, 'utf8')
  const lines = text.split('\n')

  for (const rule of RULES) {
    if (!rule.test(rel)) continue
    for (const match of text.matchAll(rule.pattern)) {
      const line = lineOf(text, match.index ?? 0)
      if (lines[line - 1]?.includes(`layer-allow: ${rule.id}`)) continue
      violations.push(`${rel}:${line}  [${rule.id}] ${rule.message}`)
    }
  }
}

if (violations.length > 0) {
  console.error('前端分层检查未通过：')
  for (const v of violations) console.error('  ' + v)
  process.exit(1)
}
console.log('前端分层检查通过（R1–R6）')
