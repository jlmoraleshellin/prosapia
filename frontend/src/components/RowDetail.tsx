import { Fragment, useState } from 'react'
import type { ColumnMeta, PathRef, RowDetail as Detail } from '../api'
import { basename, fmt } from '../frame'
import { setRoute } from '../route'
import { chip, h4, input, link } from '../ui'
import FileView from './FileView'

export default function RowDetail({
  detail,
  columns,
  onViewStructure,
}: {
  detail: Detail
  columns: ColumnMeta[]
  onViewStructure: (path: string, label: string) => void
}) {
  const [textPath, setTextPath] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const q = search.trim().toLowerCase()
  const paths = new Map(detail.paths.map((p) => [p.column, p]))
  // One group of fields per table of the lineage, the row's own first.
  const groups = new Map<string, string[]>()
  for (const c of columns) {
    const v = detail.row[c.name]
    if (c.name === 'name' || v == null || v === '') continue
    if (q && !c.name.toLowerCase().includes(q) && !String(v).toLowerCase().includes(q)) continue
    const source = c.source === 'own' ? detail.table : c.source
    groups.set(source, [...(groups.get(source) ?? []), c.name])
  }

  const action = (p: PathRef) =>
    !p.exists ? (
      <span className="text-zinc-400">(not found)</span>
    ) : p.kind === 'structure' ? (
      <span className={link} onClick={() => onViewStructure(p.path, p.column)}>view</span>
    ) : p.kind === 'text' ? (
      <span className={link} onClick={() => setTextPath(textPath === p.path ? null : p.path)}>{textPath === p.path ? 'hide' : 'text'}</span>
    ) : null

  return (
    <div className="space-y-3 px-4 pb-4">
      <div className="sticky top-0 z-10 -mx-4 border-b border-zinc-100 bg-white px-4 py-2">
        <input className={input + ' w-full'} type="search" placeholder="Search fields and values…" value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      {!q && detail.lineage.length > 0 && (
        <div>
          <h4 className={h4}>Lineage</h4>
          <div className="flex flex-wrap items-center gap-1">
            {detail.lineage.map((a, i) => (
              <Fragment key={a.table + a.name}>
                {i > 0 && <span className="text-zinc-300">←</span>}
                <span className={chip + ' cursor-pointer hover:bg-indigo-100'} onClick={() => setRoute({ table: a.table, row: a.name })}>
                  <span className="text-indigo-400">{a.table}</span> {a.name}
                </span>
              </Fragment>
            ))}
          </div>
        </div>
      )}
      {!q && detail.children.length > 0 && (
        <div>
          <h4 className={h4}>Children</h4>
          <div className="space-y-1">
            {detail.children.map((c) => (
              <div key={c.table} className="flex flex-wrap items-center gap-1">
                <span className="mr-1 font-mono text-[11px] text-zinc-500">{c.table}</span>
                {c.names.slice(0, 40).map((n) => (
                  <span className={chip + ' cursor-pointer hover:bg-indigo-100'} key={n} onClick={() => setRoute({ table: c.table, row: n })}>{n}</span>
                ))}
                {c.names.length > 40 && <span className="text-xs text-zinc-500">+{c.names.length - 40} more</span>}
              </div>
            ))}
          </div>
        </div>
      )}
      {textPath && <FileView path={textPath} />}
      {[...groups].map(([source, keys]) => (
        // Ancestor tables start folded; a search opens whatever it hits.
        <details key={source + (q ? '?' : '')} className="group" open={!!q || source === detail.table}>
          <summary className={h4 + ' cursor-pointer list-none'}>
            <span className="mr-1 inline-block transition-transform group-open:rotate-90">▸</span>
            {source} <span className="font-normal text-zinc-400">({keys.length})</span>
          </summary>
          <div className="kv">
            {keys.map((k) => {
              const v = detail.row[k]
              const p = paths.get(k)
              return (
                <Fragment key={k}>
                  <span className="k">{k}</span>
                  {p ? (
                    <span className="flex min-w-0 items-baseline gap-1.5">
                      <span className="truncate font-mono text-[11px]" title={p.path}>{basename(p.path)}</span>
                      <span className="flex-none">{action(p)}</span>
                    </span>
                  ) : (
                    <span className="v" title={String(v)}>{fmt(v)}</span>
                  )}
                </Fragment>
              )
            })}
          </div>
        </details>
      ))}
      {q && !groups.size && <div className="text-xs text-zinc-500">No field or value matches “{search}”.</div>}
    </div>
  )
}
