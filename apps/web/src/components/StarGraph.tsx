import { useEffect, useMemo, useRef, useState } from 'react'
import {
  forceCenter,
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from 'd3-force'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/**
 * 星链图（v1.9.0 P3i）：布局交给 **d3-force**，不再自己写物理。
 *
 * 语义与 d3 官方一致：
 *   - velocity Verlet 积分；alpha 从 1 冷却到 alphaMin 自动停表
 *   - 拖节点：钉 fx/fy + alphaTarget(0.3).restart() 加热 → 邻居被弹簧带得跟动
 *   - 松手：fx/fy=null、alphaTarget(0) → 回弹收敛
 *
 * 渲染仍走 SVG：节点半径/字号乘 1/zoom，屏幕尺寸恒定（缩放只放大间距）。
 */

export type StarNode = {
  id: string
  label: string
  kind: string
  size?: number
  source?: string
}

export type StarEdge = { source: string; target: string }

// 初始占位；真实尺寸由 ResizeObserver 量（viewBox 与像素 1:1）
const DEFAULT_W = 900
const DEFAULT_H = 560

type SimNode = StarNode & SimulationNodeDatum & { r: number }
type SimLink = SimulationLinkDatum<SimNode>

function radiusOf(n: StarNode) {
  return 3.5 + Math.min(n.size ?? 1, 8) * 1.1
}

function colorOf(n: StarNode) {
  if (n.kind === 'memory') return '#d97706'
  if (n.source === 'common') return '#7c3aed'
  return 'var(--primary)'
}

export default function StarGraph({
  nodes,
  edges,
  seed,
  onSelect,
}: {
  nodes: StarNode[]
  edges: StarEdge[]
  seed: string | null
  onSelect: (slug: string, kind: string) => void
}) {
  const [, forceRender] = useState(0)
  const [size, setSize] = useState({ w: DEFAULT_W, h: DEFAULT_H })
  const simRef = useRef<Simulation<SimNode, SimLink> | null>(null)
  const nodeMapRef = useRef<Map<string, SimNode>>(new Map())
  const tickRef = useRef(0)

  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [hover, setHover] = useState<string | null>(null)
  const [panning, setPanning] = useState(false)
  const [movingNode, setMovingNode] = useState<string | null>(null)
  const [tip, setTip] = useState<{ x: number; y: number; id: string } | null>(null)

  // 实测容器尺寸 → viewBox 与像素 1:1，圆才能撑满高度
  useEffect(() => {
    const el = wrapRef.current
    if (!el) return
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect()
      if (r.width > 0 && r.height > 0) setSize({ w: Math.round(r.width), h: Math.round(r.height) })
    })
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  const W = size.w
  const H = size.h

  const panDrag = useRef<{ x: number; y: number; px: number; py: number } | null>(null)
  const nodeDrag = useRef<{ id: string } | null>(null)
  const dragMoved = useRef(false)
  const wrapRef = useRef<HTMLDivElement | null>(null)
  const gRef = useRef<SVGGElement | null>(null)

  const neighbors = useMemo(() => {
    const m = new Map<string, Set<string>>()
    for (const e of edges) {
      if (!m.has(e.source)) m.set(e.source, new Set())
      if (!m.has(e.target)) m.set(e.target, new Set())
      m.get(e.source)!.add(e.target)
      m.get(e.target)!.add(e.source)
    }
    return m
  }, [edges])

  // 数据变化 → 重建 d3 模拟并点火
  useEffect(() => {
    const simNodes: SimNode[] = nodes.map((n) => ({ ...n, r: radiusOf(n) }))
    const map = new Map(simNodes.map((n) => [n.id, n]))
    nodeMapRef.current = map

    const links: SimLink[] = edges
      .map((e) => ({ source: map.get(e.source)!, target: map.get(e.target)! }))
      .filter((l) => l.source && l.target)

    const sim = forceSimulation<SimNode, SimLink>(simNodes)
      .force('charge', forceManyBody<SimNode>().strength(-760).distanceMax(520))
      .force(
        'link',
        forceLink<SimNode, SimLink>(links)
          .distance((l) => {
            const s = l.source as SimNode
            const t = l.target as SimNode
            return 88 + ((s?.r ?? 6) + (t?.r ?? 6)) * 2
          })
          .strength(0.055)
      )
      .force(
        'collide',
        forceCollide<SimNode>()
          .radius((d) => d.r + 26)
          .iterations(2)
      )
      .force('center', forceCenter<SimNode>(W / 2, H / 2))
      .force('x', forceX<SimNode>(W / 2).strength(0.02))
      .force('y', forceY<SimNode>(H / 2).strength(0.03))
    // 圆形边界：半径取画布短边的一半（viewBox 与像素 1:1）
    // —— 椭圆会把图拉扁，方形会把节点推到四角；圆才是"团"的正确外形。
    const R = Math.min(W, H) / 2 - 16
    const CX = W / 2
    const CY = H / 2
    sim.force('bounds', () => {
      for (const nd of simNodes) {
        if (typeof nd.x !== 'number' || typeof nd.y !== 'number') continue
        const dx = nd.x - CX
        const dy = nd.y - CY
        const d = Math.hypot(dx, dy)
        const maxD = R - nd.r
        if (d <= maxD || d === 0) continue
        const k = maxD / d
        // 软回推：拉回 60%，保留一点弹性，边缘不会像硬墙
        nd.x = CX + dx * (1 - (1 - k) * 0.6)
        nd.y = CY + dy * (1 - (1 - k) * 0.6)
        nd.vx = (nd.vx ?? 0) * 0.7
        nd.vy = (nd.vy ?? 0) * 0.7
      }
    })

    sim.alphaTarget(0)
    sim.alpha(1)
    // 节点多时加速冷却 + 降低渲染频率，否则 300 轮 tick 在 SVG 里要跑二十多秒
    const big = simNodes.length > 150
    sim.alphaDecay(big ? 0.05 : 0.0228)
    sim.alphaMin(big ? 0.02 : 0.012)

    sim.on('tick', () => {
      tickRef.current += 1
      // 隔帧渲染：节点多时每 3 帧才重排一次 SVG
      const stride = simNodes.length > 150 ? 3 : 2
      if (tickRef.current % stride === 0) forceRender((v) => v + 1)
    })

    simRef.current = sim
    forceRender((v) => v + 1)

    return () => {
      sim.stop()
      simRef.current = null
    }
  }, [nodes, edges, W, H])

  const clampZoom = (z: number) => Math.min(2.5, Math.max(0.5, z))
  const zoomRef = useRef(zoom)
  zoomRef.current = zoom
  const panRef = useRef(pan)
  panRef.current = pan

  function applyZoom(next: number) {
    const z0 = zoomRef.current
    const z2 = clampZoom(next)
    if (z2 === z0) return
    const cx = W / 2
    const cy = H / 2
    const p0 = panRef.current
    setPan({ x: cx - (z2 / z0) * (cx - p0.x), y: cy - (z2 / z0) * (cy - p0.y) })
    setZoom(z2)
  }

  function resetView() {
    setZoom(1)
    setPan({ x: 0, y: 0 })
    simRef.current?.alpha(0.6).restart()
  }

  function toGraphPoint(clientX: number, clientY: number) {
    const ctm = gRef.current?.getScreenCTM()
    if (!ctm) return { x: 0, y: 0 }
    const pt = new DOMPoint(clientX, clientY).matrixTransform(ctm.inverse())
    return { x: pt.x, y: pt.y }
  }

  function startNodeDrag(e: React.MouseEvent, id: string) {
    const sim = simRef.current
    const nd = nodeMapRef.current.get(id)
    if (!sim || !nd) return
    e.stopPropagation()
    const p = toGraphPoint(e.clientX, e.clientY)
    nd.fx = p.x
    nd.fy = p.y
    nodeDrag.current = { id }
    dragMoved.current = false
    setMovingNode(id)
    setHover(id)
    // d3 惯用法：加热并重启，邻居被弹簧拉着动
    sim.alphaTarget(0.3).restart()
  }

  function moveNodeDrag(clientX: number, clientY: number) {
    const sim = simRef.current
    const nd = nodeDrag.current ? nodeMapRef.current.get(nodeDrag.current.id) : null
    if (!sim || !nd) return
    const p = toGraphPoint(clientX, clientY)
    nd.fx = p.x
    nd.fy = p.y
    dragMoved.current = true
    if (sim.alpha() < 0.3) sim.alphaTarget(0.3).restart()
  }

  function endNodeDrag() {
    const sim = simRef.current
    if (nodeDrag.current) {
      const nd = nodeMapRef.current.get(nodeDrag.current.id)
      if (nd) {
        nd.fx = null
        nd.fy = null
      }
      sim?.alphaTarget(0)
    }
    nodeDrag.current = null
    setMovingNode(null)
  }

  const map = nodeMapRef.current
  const inv = 1 / zoom

  // 标签避让：按重要度贪心放置，与已放置标签重叠就不画（字被压的主因）
  const visibleLabels = (() => {
    const set = new Set<string>()
    const placed: { x1: number; y1: number; x2: number; y2: number }[] = []
    const cands: { id: string; x1: number; y1: number; x2: number; y2: number; p: number }[] = []
    for (const n of nodes) {
      const nd = map.get(n.id)
      if (!nd) continue
      const isSeed = seed === n.id
      const isHover = hover === n.id
      const isNeighbor = hover ? (neighbors.get(hover)?.has(n.id) ?? false) : false
      const labelMin = zoom >= 1.5 ? 2 : zoom >= 1 ? 4 : 6
      if (!(isSeed || isHover || isNeighbor || (n.size ?? 1) >= labelMin)) continue
      const text = n.label.length > 14 ? `${n.label.slice(0, 14)}…` : n.label
      const fs = 11 / zoom
      const w = text.length * fs * 1.05
      const h = fs * 1.4
      const x1 = (nd.x ?? 0) - w / 2
      const y1 = (nd.y ?? 0) + nd.r / zoom + 4 / zoom
      cands.push({
        id: n.id,
        x1,
        y1,
        x2: x1 + w,
        y2: y1 + h,
        p: (isSeed ? 1e6 : 0) + (isHover ? 1e6 : 0) + (isNeighbor ? 1e5 : 0) + (n.size ?? 0),
      })
    }
    cands.sort((a, b) => b.p - a.p)
    for (const c of cands) {
      const hit = placed.some(
        (o) => !(c.x2 < o.x1 || o.x2 < c.x1 || c.y2 < o.y1 || o.y2 < c.y1)
      )
      if (hit) continue
      placed.push(c)
      set.add(c.id)
    }
    return set
  })()

  return (
    <div ref={wrapRef} className="relative h-full w-full">
      <svg
        data-testid="wiki-graph"
        viewBox={`0 0 ${W} ${H}`}
        className={cn(
          'h-full w-full select-none',
          panning ? 'cursor-grabbing' : movingNode ? 'cursor-move' : 'cursor-grab'
        )}
        role="img"
        aria-label="星链图"
        onWheel={(e) => applyZoom(zoomRef.current * Math.exp(-e.deltaY * 0.0015))}
        onMouseDown={(e) => {
          if ((e.target as Element).closest('[data-node-hit]')) return
          panDrag.current = { x: e.clientX, y: e.clientY, px: pan.x, py: pan.y }
          setPanning(true)
        }}
        onMouseMove={(e) => {
          if (nodeDrag.current) {
            moveNodeDrag(e.clientX, e.clientY)
            return
          }
          if (!panDrag.current) return
          setPan({
            x: panDrag.current.px + (e.clientX - panDrag.current.x),
            y: panDrag.current.py + (e.clientY - panDrag.current.y),
          })
        }}
        onMouseUp={() => {
          endNodeDrag()
          panDrag.current = null
          setPanning(false)
        }}
        onMouseLeave={() => {
          endNodeDrag()
          panDrag.current = null
          setPanning(false)
          setHover(null)
          setTip(null)
        }}
      >
        <defs>
          <marker
            id="plw-arrow"
            viewBox="0 0 6 6"
            refX="5"
            refY="3"
            markerWidth="5"
            markerHeight="5"
            orient="auto-start-reverse"
          >
            <path d="M0,0 L6,3 L0,6 z" fill="var(--primary)" />
          </marker>
        </defs>

        <g ref={gRef} transform={`translate(${pan.x} ${pan.y}) scale(${zoom})`}>
          {edges.map((edge, i) => {
            const a = map.get(edge.source)
            const b = map.get(edge.target)
            if (!a || !b) return null
            const active = hover !== null && (edge.source === hover || edge.target === hover)
            const dim = hover !== null && !active
            return (
              <line
                key={`${edge.source}-${edge.target}-${i}`}
                x1={a.x}
                y1={a.y}
                x2={b.x}
                y2={b.y}
                strokeWidth={(active ? 2.2 : dim ? 0.7 : 1.2) * inv}
                markerEnd={active ? 'url(#plw-arrow)' : undefined}
                style={{
                  stroke: active ? 'var(--primary)' : 'var(--muted-foreground)',
                  opacity: dim ? 0.18 : active ? 0.9 : 0.42,
                }}
              />
            )
          })}
          {nodes.map((node) => {
            const nd = map.get(node.id)
            if (!nd) return null
            const x = nd.x ?? W / 2
            const y = nd.y ?? H / 2
            const baseR = nd.r * inv
            const isSeed = seed === node.id
            const isHover = hover === node.id
            const r = isHover ? baseR * 1.35 : baseR
            const showLabel = visibleLabels.has(node.id)
            const label = node.label.length > 14 ? `${node.label.slice(0, 14)}…` : node.label
            return (
              <g
                key={node.id}
                data-testid={`graph-node-${node.id}`}
                style={{ cursor: movingNode === node.id ? 'grabbing' : 'grab' }}
                onClick={() => {
                  if (dragMoved.current) {
                    dragMoved.current = false
                    return
                  }
                  onSelect(node.id, node.kind)
                }}

                onMouseDown={(e) => startNodeDrag(e, node.id)}
                onMouseEnter={(e) => {
                  setHover(node.id)
                  const rect = wrapRef.current?.getBoundingClientRect()
                  setTip({
                    x: e.clientX - (rect?.left ?? 0),
                    y: e.clientY - (rect?.top ?? 0),
                    id: node.id,
                  })
                }}
                onMouseMove={(e) => {
                  const rect = wrapRef.current?.getBoundingClientRect()
                  setTip({
                    x: e.clientX - (rect?.left ?? 0),
                    y: e.clientY - (rect?.top ?? 0),
                    id: node.id,
                  })
                }}
                onMouseLeave={() => {
                  setHover(null)
                  setTip(null)
                }}
              >
                <circle data-node-hit cx={x} cy={y} r={r + 6 * inv} fill="transparent" />
                <circle
                  cx={x}
                  cy={y}
                  r={r}
                  style={{
                    fill: colorOf(node),
                    opacity: isSeed ? 1 : isHover ? 1 : 0.9,
                    stroke: isSeed || isHover ? 'var(--foreground)' : 'var(--background)',
                    filter: isHover ? 'drop-shadow(0 0 6px rgba(0,0,0,.35))' : 'none',
                  }}
                  strokeWidth={1.5 * inv}
                />
                {showLabel && (
                  <text
                    x={x}
                    y={y + r + 13 * inv}
                    textAnchor="middle"
                    fontSize={(isHover ? 12 : 11) * inv}
                    style={{
                      fill: isSeed || isHover ? 'var(--foreground)' : 'var(--muted-foreground)',
                      pointerEvents: 'none',
                      paintOrder: 'stroke',
                      stroke: 'var(--background)',
                      strokeWidth: 3 * inv,
                      strokeLinejoin: 'round',
                    }}
                  >
                    {label}
                  </text>
                )}
              </g>
            )
          })}
        </g>
      </svg>

      <div className="pointer-events-none absolute left-3 top-3 rounded bg-background/85 px-2 py-1 text-[10px] text-muted-foreground">
        拖节点看邻居跟动 · 拖空白平移 · 滚轮缩放 · 悬停看邻居 · 单击打开概念
      </div>

      <div className="absolute bottom-3 right-3 flex items-center gap-0.5 rounded-md border border-border bg-background/95 p-1 shadow-sm">
        <Button
          size="sm"
          variant="ghost"
          className="h-7 w-7 p-0 text-base leading-none"
          data-testid="wiki-graph-zoom-out"
          onClick={() => applyZoom(zoomRef.current / 1.25)}
        >
          −
        </Button>
        <span className="w-10 text-center text-[11px] tabular-nums text-muted-foreground">
          {Math.round(zoom * 100)}%
        </span>
        <Button
          size="sm"
          variant="ghost"
          className="h-7 w-7 p-0 text-base leading-none"
          data-testid="wiki-graph-zoom-in"
          onClick={() => applyZoom(zoomRef.current * 1.25)}
        >
          ＋
        </Button>
        <Button
          size="sm"
          variant="ghost"
          className="h-7 px-2 text-[11px]"
          data-testid="wiki-graph-reset-view"
          onClick={resetView}
        >
          复位
        </Button>
      </div>

      {tip && map.get(tip.id) && (
        <div
          data-testid="wiki-graph-tip"
          className="pointer-events-none absolute z-10 max-w-[240px] rounded-md border border-border bg-popover px-2 py-1.5 text-[11px] shadow-md"
          style={{ left: tip.x + 14, top: tip.y + 14 }}
        >
          <p className="truncate font-medium">{map.get(tip.id)!.label}</p>
          <p className="text-muted-foreground">
            {map.get(tip.id)!.kind === 'memory' ? '记忆' : '概念'} ·{' '}
            {neighbors.get(tip.id)?.size ?? 0} 条连边
          </p>
          <p className="mt-0.5 text-muted-foreground/70">
            {map.get(tip.id)!.kind === 'memory' ? '记忆无详情页' : '点击打开概念'}
          </p>
        </div>
      )}
    </div>
  )
}
