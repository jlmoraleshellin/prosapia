import { hierarchy, tree } from 'd3-hierarchy'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { Leaf, TableNode, Tree } from '../api'
import { setRoute } from '../route'
import { btn } from '../ui'
import { ExpandIcon } from './icons'

type Datum = { node: TableNode | null; children: Datum[] }
type Pan = { x: number; y: number; k: number }

const W = 190
const HEAD = 46
const LEAF_H = 20
const GAP_X = 22
const GAP_Y = 34
const PAD = 16
const MIN_K = 0.3
const MAX_K = 2

function nodeHeight(n: TableNode) {
  return HEAD + n.leaves.length * LEAF_H + (n.leaves.length ? 4 : 0)
}

const clampK = (k: number) => Math.min(MAX_K, Math.max(MIN_K, k))

// Generations run top to bottom. Drag to pan, scroll (or pinch) to zoom.
export default function TreeView({ tree: t, table, leaf, full, onFull }: { tree: Tree; table?: string; leaf?: string; full: boolean; onFull: (full: boolean) => void }) {
  const layout = useMemo(() => {
    const byName = new Map(t.tables.map((n) => [n.name, { node: n, children: [] as Datum[] }]))
    const roots: Datum[] = []
    // A merged table hangs under its deepest source, one level past the tables it joins.
    const depth = (n: TableNode): number => {
      const up = n.sources.length ? n.sources : n.parent ? [n.parent] : []
      return Math.max(-1, ...up.map((p) => byName.get(p)?.node).filter((p): p is TableNode => !!p).map(depth)) + 1
    }
    for (const d of byName.values()) {
      const n = d.node!
      const up = n.sources.length ? n.sources.slice().sort((a, b) => depth(byName.get(b)!.node!) - depth(byName.get(a)!.node!))[0] : n.parent
      const parent = up ? byName.get(up) : undefined
      ;(parent ? parent.children : roots).push(d)
    }
    const root = tree<Datum>().nodeSize([W + GAP_X, 1]).separation(() => 1)(hierarchy<Datum>({ node: null, children: roots }))
    const nodes = root.descendants().filter((d) => d.data.node)
    // Each row is as tall as its tallest table; depth 0 is the synthetic root.
    const rowH: number[] = []
    for (const d of nodes) rowH[d.depth - 1] = Math.max(rowH[d.depth - 1] ?? 0, nodeHeight(d.data.node!))
    const rowY = rowH.map((_, i) => rowH.slice(0, i).reduce((sum, h) => sum + h + GAP_Y, 0))
    const minX = Math.min(0, ...nodes.map((d) => d.x))
    const pos = new Map(nodes.map((d) => [d.data.node!.name, { x: d.x - minX, y: rowY[d.depth - 1], h: nodeHeight(d.data.node!) }]))
    const width = Math.max(0, ...[...pos.values()].map((p) => p.x)) + W
    const height = Math.max(0, ...[...pos.values()].map((p) => p.y + p.h))
    return { pos, width, height }
  }, [t])

  const box = useRef<HTMLDivElement>(null)
  const [pan, setPan] = useState<Pan>({ x: PAD, y: PAD, k: 1 })
  const drag = useRef<{ x: number; y: number; px: number; py: number; moved: boolean } | null>(null)

  const place = (k: number, middle: boolean) => {
    const el = box.current!
    setPan({ k, x: Math.max(PAD, (el.clientWidth - layout.width * k) / 2), y: middle ? Math.max(PAD, (el.clientHeight - layout.height * k) / 2) : PAD })
  }
  const fit = () => {
    const el = box.current!
    place(clampK(Math.min(1, el.clientWidth / (layout.width + 2 * PAD), el.clientHeight / (layout.height + 2 * PAD))), true)
  }
  // Expanded, the whole tree fits; in the sidebar it starts at full size, on the open
  // table when it is too wide to show whole, and pans.
  const start = () => {
    const el = box.current!
    const p = table ? layout.pos.get(table) : undefined
    if (!p || layout.width + 2 * PAD <= el.clientWidth) return place(1, false)
    setPan({ k: 1, x: (el.clientWidth - W) / 2 - p.x, y: Math.min(PAD, (el.clientHeight - p.h) / 2 - p.y) })
  }
  // Placed again when the tree changes shape or fills the window, not on every refresh.
  const shape = `${full}|${layout.width}|${layout.height}`
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => (full ? fit() : start()), [shape])

  // Bring the open table into view when it was picked elsewhere.
  useEffect(() => {
    const el = box.current!
    const p = table ? layout.pos.get(table) : undefined
    if (!p) return
    setPan((v) => {
      const left = v.x + p.x * v.k
      const top = v.y + p.y * v.k
      const seen = left >= 0 && top >= 0 && left + W * v.k <= el.clientWidth && top + p.h * v.k <= el.clientHeight
      return seen ? v : { ...v, x: (el.clientWidth - W * v.k) / 2 - p.x * v.k, y: Math.max(PAD, (el.clientHeight - p.h * v.k) / 2) - p.y * v.k }
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [table, shape])

  const zoom = (factor: number, cx: number, cy: number) =>
    setPan((v) => {
      const k = clampK(v.k * factor)
      return { k, x: cx - ((cx - v.x) * k) / v.k, y: cy - ((cy - v.y) * k) / v.k }
    })

  useEffect(() => {
    const el = box.current!
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const r = el.getBoundingClientRect()
      // A pinch arrives as small ctrl+wheel steps, a mouse wheel as big plain ones.
      zoom(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), e.clientX - r.left, e.clientY - r.top)
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [])

  const zoomCenter = (factor: number) => zoom(factor, box.current!.clientWidth / 2, box.current!.clientHeight / 2)
  const open = (patch: Parameters<typeof setRoute>[0]) => {
    setRoute(patch)
    onFull(false)
  }

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-none items-center gap-1 border-b border-zinc-200 px-2 py-1.5">
        <span className="px-1 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">Workflow</span>
        <span className="flex-1" />
        <button className={btn + ' h-6 px-2'} onClick={() => zoomCenter(1 / 1.25)} title="Zoom out">−</button>
        <button className={btn + ' h-6 px-2'} onClick={() => zoomCenter(1.25)} title="Zoom in">+</button>
        <button className={btn + ' h-6 px-2'} onClick={fit} title="Fit the whole tree in the panel">Fit</button>
        <button className={btn + ' h-6 px-1.5'} onClick={() => onFull(!full)} title={full ? 'Back to the sidebar' : 'Fill the window'}>
          <ExpandIcon expanded={full} />
        </button>
      </div>
      <div
        ref={box}
        className="relative min-h-0 flex-1 cursor-grab touch-none select-none overflow-hidden active:cursor-grabbing"
        onPointerDown={(e) => {
          if (e.button === 0) drag.current = { x: e.clientX, y: e.clientY, px: pan.x, py: pan.y, moved: false }
        }}
        onPointerMove={(e) => {
          const d = drag.current
          if (!d) return
          const dx = e.clientX - d.x
          const dy = e.clientY - d.y
          if (!d.moved && Math.hypot(dx, dy) < 4) return
          d.moved = true
          e.currentTarget.setPointerCapture(e.pointerId)
          setPan((v) => ({ ...v, x: d.px + dx, y: d.py + dy }))
        }}
        onPointerUp={() => {
          // Keep `moved` until the click that follows a drag has been swallowed.
          if (!drag.current?.moved) drag.current = null
        }}
        onPointerCancel={() => {
          drag.current = null
        }}
        onClickCapture={(e) => {
          if (drag.current?.moved) e.stopPropagation()
          drag.current = null
        }}
      >
        <div className="absolute left-0 top-0 origin-top-left" style={{ width: layout.width, height: layout.height, transform: `translate(${pan.x}px,${pan.y}px) scale(${pan.k})` }}>
          <svg width={layout.width} height={layout.height} className="absolute left-0 top-0 overflow-visible">
            {t.edges.map((e) => {
              const a = layout.pos.get(e.from)
              const b = layout.pos.get(e.to)
              if (!a || !b) return null
              const x1 = a.x + W / 2
              const y1 = a.y + a.h
              const x2 = b.x + W / 2
              const my = (y1 + b.y) / 2
              return (
                <path
                  key={`${e.kind}:${e.from}>${e.to}`}
                  fill="none"
                  strokeWidth={1.5}
                  className={e.kind === 'merge' ? 'stroke-indigo-400' : 'stroke-zinc-300'}
                  strokeDasharray={e.kind === 'merge' ? '5 4' : undefined}
                  d={`M${x1},${y1} C${x1},${my} ${x2},${my} ${x2},${b.y}`}
                />
              )
            })}
          </svg>
          {t.tables.map((n) => {
            const p = layout.pos.get(n.name)!
            const selected = n.name === table
            const look = [
              selected ? 'border-indigo-500 ring-1 ring-indigo-500' : 'border-zinc-200 hover:border-indigo-400',
              !n.collected ? 'border-dashed bg-zinc-50' : n.tool === 'merge' ? 'bg-violet-50' : 'bg-white',
            ]
            return (
              <div
                key={n.name}
                className={`absolute cursor-pointer rounded-[10px] border shadow-sm ${look.join(' ')}`}
                style={{ left: p.x, top: p.y, width: W, height: p.h }}
                onClick={() => open({ table: n.name, leaf: undefined })}
              >
                <div className="flex items-baseline gap-2 px-3 pt-2">
                  <span className="truncate text-[12.5px] font-semibold leading-[18px] text-zinc-900" title={n.name}>{n.name}</span>
                  {n.gen !== null && <span className="ml-auto flex-none font-mono text-[11px] text-zinc-500">g{n.gen}</span>}
                </div>
                <div className="truncate px-3 text-[11px] leading-4 text-zinc-500">
                  {n.collected ? `${n.n_rows} rows` : n.registered ? 'not collected' : ''}
                  {n.tool ? ` · ${n.tool}` : ''}
                </div>
                <div className="px-2 pt-1">
                  {n.leaves.map((l) => (
                    <LeafPill key={l.name} leaf={l} selected={selected && leaf === l.name} onClick={() => open({ table: n.name, leaf: l.name, row: undefined })} />
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      </div>
      <div className="flex flex-none items-center gap-3 border-t border-zinc-200 px-3 py-1.5 text-[11px] text-zinc-500">
        <span className="flex items-center gap-1"><i className="h-2 w-2 rounded-full bg-emerald-500" /> collected</span>
        <span className="flex items-center gap-1"><i className="h-2 w-2 rounded-full bg-amber-400" /> submitted</span>
        <span className="flex items-center gap-1"><i className="h-2 w-2 rounded-full bg-zinc-400" /> reserved</span>
        <span className="flex items-center gap-1"><i className="h-0 w-4 border-t border-dashed border-indigo-400" /> merge</span>
      </div>
    </div>
  )
}

const DOT = { reserved: 'bg-zinc-400', submitted: 'bg-amber-400', collected: 'bg-emerald-500' }

function LeafPill({ leaf, selected, onClick }: { leaf: Leaf; selected: boolean; onClick: () => void }) {
  const t = leaf.tasks
  const tasks = t.n ? (t.executor === 'slurm' ? `${t.n} tasks` : `${t.ok}/${t.n}${t.failed ? ` ✗${t.failed}` : ''}`) : ''
  const right = leaf.rows
    ? `${leaf.rows.ok} ok${leaf.rows.other ? ` · ${leaf.rows.other} other` : ''}`
    : tasks || leaf.status
  return (
    <div
      className={`mb-[3px] flex h-[17px] items-center gap-1.5 rounded-[5px] px-1.5 ${selected ? 'bg-indigo-100 ring-1 ring-indigo-400' : 'bg-zinc-100 hover:bg-indigo-50'}`}
      title={`${leaf.name} · ${right}`}
      onClick={(e) => {
        e.stopPropagation()
        onClick()
      }}
    >
      <i className={`h-[7px] w-[7px] flex-none rounded-full ${DOT[leaf.status]}`} />
      <span className="truncate text-[11px] leading-none text-zinc-700">{leaf.name}</span>
      <span className="ml-auto flex-none text-[10px] leading-none text-zinc-500">{right}</span>
    </div>
  )
}
