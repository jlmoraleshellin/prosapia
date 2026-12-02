import { useState } from 'react'
import { btn, btnPrimary } from '../ui'

// Which ancestor tables lend their columns: `null` is all of them, `[]` none.
export default function LineagePicker({ ancestors, picked, onChange }: { ancestors: string[]; picked: string[]; onChange: (lineage: string[] | null) => void }) {
  const [open, setOpen] = useState(false)
  const all = picked.length === ancestors.length
  const toggle = (a: string) => {
    const next = ancestors.filter((x) => picked.includes(x) !== (x === a))
    onChange(next.length === ancestors.length ? null : next)
  }
  return (
    <span className="relative">
      <button className={open ? btnPrimary : btn} onClick={() => setOpen(!open)} title="Join the ancestor tables' columns: all of them, or pick tables">
        Lineage · {all ? 'all' : picked.length ? `${picked.length} of ${ancestors.length}` : 'off'}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-10" onClick={() => setOpen(false)} />
          <div className="absolute right-0 top-8 z-20 flex max-h-[60vh] w-64 flex-col rounded-md border border-zinc-200 bg-white shadow-lg">
            <label className="flex flex-none cursor-pointer items-center gap-2 border-b border-zinc-100 px-2 py-2 text-xs font-medium text-zinc-700">
              <input
                type="checkbox"
                className="flex-none accent-indigo-600"
                checked={picked.length > 0}
                ref={(el) => {
                  if (el) el.indeterminate = picked.length > 0 && !all
                }}
                onChange={(e) => onChange(e.target.checked ? null : [])}
              />
              All ancestor tables
            </label>
            <div className="min-h-0 overflow-auto px-2 py-1">
              {ancestors.map((a) => (
                <label key={a} className="flex cursor-pointer items-center gap-2 py-1 text-xs">
                  <input type="checkbox" className="flex-none accent-indigo-600" checked={picked.includes(a)} onChange={() => toggle(a)} />
                  <span className="truncate text-zinc-700" title={a}>{a}</span>
                </label>
              ))}
            </div>
          </div>
        </>
      )}
    </span>
  )
}
