import { useSyncExternalStore } from 'react'

// `#/<table>?row=<name>&leaf=<leaf>&lineage=<table>&lineage=<table>`: where the user
// is, shareable. `lineage` lists the ancestor tables joined in: null is all of them
// (the default), `joined=0` none.
export type Route = { table?: string; row?: string; leaf?: string; lineage: string[] | null }

export function parseRoute(hash = location.hash): Route {
  const m = /^#\/?([^?]*)(?:\?(.*))?$/.exec(hash)
  const table = m?.[1] ? decodeURIComponent(m[1]) : undefined
  const p = new URLSearchParams(m?.[2] ?? '')
  const picked = p.getAll('lineage')
  return {
    table,
    row: p.get('row') ?? undefined,
    leaf: p.get('leaf') ?? undefined,
    lineage: p.get('joined') === '0' ? [] : picked.length ? picked : null,
  }
}

export function routeHash(r: Route): string {
  const p = new URLSearchParams()
  if (r.row) p.set('row', r.row)
  if (r.leaf) p.set('leaf', r.leaf)
  if (r.lineage && !r.lineage.length) p.set('joined', '0')
  for (const t of r.lineage ?? []) p.append('lineage', t)
  const qs = p.toString()
  return `#/${encodeURIComponent(r.table ?? '')}${qs ? '?' + qs : ''}`
}

export function setRoute(patch: Partial<Route>) {
  const next = { ...parseRoute(), ...patch }
  if (patch.table !== undefined && patch.table !== parseRoute().table) {
    if (patch.row === undefined) next.row = undefined
    if (patch.leaf === undefined) next.leaf = undefined
    // A picked subset names another table's ancestors; all-or-none carries over.
    if (patch.lineage === undefined && next.lineage?.length) next.lineage = null
  }
  location.hash = routeHash(next)
}

const subscribe = (cb: () => void) => {
  addEventListener('hashchange', cb)
  return () => removeEventListener('hashchange', cb)
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, () => location.hash)
  return parseRoute(hash)
}
