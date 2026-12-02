import { create } from 'zustand'
import { persist } from 'zustand/middleware'

export type PlotType = 'scatter' | 'histogram' | 'box' | 'violin' | 'heatmap'
// Filters in the same group are ANDed; groups are ORed. `not` negates one filter.
export type Filter = { id: number; col: string; group?: number; not?: boolean; min?: number | null; max?: number | null; values?: string[]; text?: string }
export type Sort = { col: string | null; dir: 1 | -1 }
export type View = {
  x?: string
  y?: string
  color?: string
  pathCol?: string
  plotType: PlotType
  bins: number
  filters: Filter[]
  sort: Sort
  search: string
  colSearch: string
  allCols: boolean
  // The ancestor tables whose columns are joined in: null is all of them, [] none.
  lineage: string[] | null
  tableCollapsed: boolean
  showFilters: boolean
}

export const defaultView: View = {
  plotType: 'scatter',
  bins: 30,
  filters: [],
  sort: { col: null, dir: 1 },
  search: '',
  colSearch: '',
  allCols: false,
  lineage: null,
  tableCollapsed: false,
  showFilters: false,
}

type Store = {
  views: Record<string, View>
  selection: Record<string, string[]>
  treeOpen: boolean
  treeWidth: number
  setView: (key: string, patch: Partial<View>) => void
  setSelection: (key: string, names: string[]) => void
  toggleTree: () => void
  setTreeWidth: (width: number) => void
}

export const useStore = create<Store>()(
  persist(
    (set) => ({
      views: {},
      selection: {},
      treeOpen: true,
      treeWidth: 400,
      setView: (key, patch) =>
        set((s) => ({ views: { ...s.views, [key]: { ...defaultView, ...s.views[key], ...patch } } })),
      setSelection: (key, names) => set((s) => ({ selection: { ...s.selection, [key]: names } })),
      toggleTree: () => set((s) => ({ treeOpen: !s.treeOpen })),
      setTreeWidth: (treeWidth) => set({ treeWidth }),
    }),
    { name: 'prosapia' },
  ),
)

export const viewKey = (run: string, table: string) => `${run}::${table}`
