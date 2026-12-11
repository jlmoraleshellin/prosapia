// Mol* is a 4.5 MB prebuilt bundle served beside the app and loaded the first
// time a structure is opened.
type Cell = { transform: { ref: string; params?: { type?: { name?: string } } }; obj?: { data: unknown } }
type Repr = { cell: Cell }
type Component = { cell: Cell; key?: string; representations: Repr[] }
type Theme = { color?: string; colorParams?: unknown }
type Plugin = {
  clear: () => Promise<void>
  managers: {
    structure: {
      hierarchy: { current: { structures: { cell: Cell; components: Component[] }[] }; remove: (refs: string[]) => Promise<void> | undefined }
      component: { updateRepresentationsTheme: (components: Component[], theme: (c: Component, r: Repr) => Theme) => Promise<unknown> | undefined }
    }
  }
  builders: { structure: { representation: { addRepresentation: (component: Cell, props: { type: string } & Theme) => Promise<unknown> } } }
  representation: { structure: { themes: { colorThemeRegistry: { get: (name: string) => { isApplicable?: (ctx: { structure: unknown }) => boolean } | undefined } } } }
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

// The colourings the toolbar offers, as Mol* colour themes; `auto` is whatever
// Mol* picked on load. Sticks and lines stay coloured by element.
export const COLOURS = [
  { name: 'auto', label: 'Auto colour' },
  { name: 'chain-id', label: 'By chain' },
  { name: 'confidence', label: 'By confidence (pLDDT)' },
  { name: 'secondary-structure', label: 'By secondary structure' },
  { name: 'sequence-id', label: 'Rainbow, N to C' },
]

// AlphaFold's bands: orange below 50, yellow to 70, light blue to 90, blue above.
const PLDDT_BANDS = { domain: [0, 100], list: { kind: 'set', colors: [[0xff7d45, 0.5], [0xffdb13, 0.7], [0x65cbf3, 0.9], [0x0053d6, 1]] } }

// A model that declares its pLDDT gets Mol*'s own confidence theme; any other file is
// read as carrying pLDDT (0-100) in its B-factor column, as predictors write it.
function themeOf(plugin: Plugin, structure: Cell, colour: string): Theme {
  if (colour !== 'confidence') return { color: colour }
  const declared = plugin.representation.structure.themes.colorThemeRegistry.get('plddt-confidence')?.isApplicable?.({ structure: structure.obj?.data })
  return declared ? { color: 'plddt-confidence' } : { color: 'uncertainty', colorParams: PLDDT_BANDS }
}

const styleOf = (r: Repr) => STYLES.find((s) => s.type === r.cell.transform.params?.type?.name)

// Make every loaded structure's polymer show exactly the `wanted` styles in the given
// colouring; ligands, ions and water keep what Mol*'s preset gave them.
export async function applyStyles(plugin: Plugin, wanted: string[], colour: string) {
  const { hierarchy, component } = plugin.managers.structure
  for (let i = 0; i < hierarchy.current.structures.length; i++) {
    // Every change rebuilds the hierarchy, so look the polymers up afresh each time.
    const polymers = () => hierarchy.current.structures[i].components.filter((c) => c.key?.includes('polymer'))
    const theme = colour === 'auto' ? {} : themeOf(plugin, hierarchy.current.structures[i].cell, colour)
    for (const style of STYLES) {
      const drawn = (c: Component) => c.representations.filter((r) => styleOf(r) === style)
      if (wanted.includes(style.type)) {
        for (const c of polymers()) if (!drawn(c).length) await plugin.builders.structure.representation.addRepresentation(c.cell, style.color ? style : { ...style, ...theme })
      } else {
        const refs = polymers().flatMap(drawn).map((r) => r.cell.transform.ref)
        if (refs.length) await hierarchy.remove(refs)
      }
    }
    if (theme.color) await component.updateRepresentationsTheme(polymers(), (_c, r) => (styleOf(r)?.color ? {} : theme))
  }
}
