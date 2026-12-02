// Mol* is a 4.5 MB prebuilt bundle served beside the app and loaded the first
// time a structure is opened.
type Cell = { transform: { ref: string; params?: { type?: { name?: string } } } }
type Component = { cell: Cell; key?: string; representations: { cell: Cell }[] }
type Plugin = {
  clear: () => Promise<void>
  managers: { structure: { hierarchy: { current: { structures: { components: Component[] }[] }; remove: (refs: string[]) => Promise<void> | undefined } } }
  builders: { structure: { representation: { addRepresentation: (component: Cell, props: { type: string; color?: string }) => Promise<unknown> } } }
}
export type MolstarViewer = {
  loadStructureFromUrl: (url: string, format: 'pdb' | 'mmcif', isBinary?: boolean, options?: unknown) => Promise<unknown>
  dispose: () => void
  plugin: Plugin
}
type Molstar = { Viewer: { create: (el: HTMLElement, options: Record<string, unknown>) => Promise<MolstarViewer> } }

declare global {
  interface Window {
    molstar?: Molstar
  }
}

let loading: Promise<Molstar> | null = null

export function loadMolstar(): Promise<Molstar> {
  if (window.molstar) return Promise.resolve(window.molstar)
  if (!loading) {
    loading = new Promise((resolve, reject) => {
      const css = document.createElement('link')
      css.rel = 'stylesheet'
      css.href = 'molstar/molstar.css'
      const js = document.createElement('script')
      js.src = 'molstar/molstar.js'
      js.onload = () => (window.molstar ? resolve(window.molstar) : reject(new Error('Mol* did not initialise')))
      js.onerror = () => {
        loading = null
        reject(new Error('could not load the Mol* viewer'))
      }
      document.head.append(css, js)
    })
  }
  return loading
}

export function structureFormat(path: string): 'pdb' | 'mmcif' {
  const lower = path.toLowerCase().replace(/\.gz$/, '')
  return lower.endsWith('.cif') || lower.endsWith('.mmcif') || lower.endsWith('.bcif') ? 'mmcif' : 'pdb'
}

// The styles the viewer toolbar toggles, as Mol* representation types.
export const STYLES = [
  { type: 'cartoon', label: 'Cartoon' },
  { type: 'ball-and-stick', label: 'Sticks', color: 'element-symbol' },
  { type: 'line', label: 'Lines', color: 'element-symbol' },
  { type: 'molecular-surface', label: 'Surface' },
]

// Make every loaded structure's polymer show exactly the `wanted` styles; ligands,
// ions and water keep what Mol*'s preset gave them.
export async function applyStyles(plugin: Plugin, wanted: string[]) {
  for (const style of STYLES) {
    const polymers = plugin.managers.structure.hierarchy.current.structures.flatMap((s) => s.components.filter((c) => c.key?.includes('polymer')))
    const drawn = (c: Component) => c.representations.filter((r) => r.cell.transform.params?.type?.name === style.type)
    if (wanted.includes(style.type)) {
      for (const c of polymers) if (!drawn(c).length) await plugin.builders.structure.representation.addRepresentation(c.cell, style)
    } else {
      const refs = polymers.flatMap(drawn).map((r) => r.cell.transform.ref)
      if (refs.length) await plugin.managers.structure.hierarchy.remove(refs)
    }
  }
}
