export interface Photo {
  /** Największa dostępna wersja (podgląd pełnoekranowy, zrzuty stron). */
  src: string
  /** Wszystkie wersje rozmiarowe — przeglądarka sama wybiera najmniejszą wystarczającą. */
  srcSet?: string
}

const files = import.meta.glob<string>('./photos/**/*.{png,jpg,jpeg,webp,avif,gif,svg}', {
  eager: true,
  query: '?url',
  import: 'default',
})

const prefix = './photos/'
const extension = /\.(png|jpe?g|webp|avif|gif|svg)$/i
// Wersje przygotowane przez scripts/optimize-photos.py: `nazwa-1200w.webp`, `nazwa-1920w.webp`.
const variant = /-(\d+)w$/
const collator = new Intl.Collator('pl', { numeric: true, sensitivity: 'base' })

interface Entry {
  path: string
  folder: string
  variants: { url: string; width: number }[]
}

const byPath = new Map<string, Entry>()

for (const [key, url] of Object.entries(files)) {
  const name = key.slice(prefix.length).toLowerCase().replace(extension, '')
  const match = variant.exec(name)
  const path = match ? name.slice(0, match.index) : name
  const slash = path.lastIndexOf('/')
  const entry = byPath.get(path) ?? { path, folder: slash === -1 ? '' : path.slice(0, slash), variants: [] }
  entry.variants.push({ url, width: match ? Number(match[1]) : 0 })
  byPath.set(path, entry)
}

const toPhoto = ({ variants }: Entry): Photo => {
  const sorted = [...variants].sort((a, b) => a.width - b.width)
  const sized = sorted.filter((item) => item.width > 0)
  return {
    src: sorted[sorted.length - 1].url,
    srcSet: sized.length > 1 ? sized.map((item) => `${item.url} ${item.width}w`).join(', ') : undefined,
  }
}

const entries = [...byPath.values()].sort((a, b) => collator.compare(a.path, b.path))

const isDirect = (source: string) => /^(https?:|data:|\/)/.test(source)

const normalize = (source: string) =>
  source
    .trim()
    .replace(/\\/g, '/')
    .replace(/^(\.?\/)+|\/+$/g, '')
    .toLowerCase()
    .replace(extension, '')

export const photo = (source = '') => {
  if (!source) return ''
  if (isDirect(source)) return source
  const entry = byPath.get(normalize(source))
  return entry ? toPhoto(entry).src : ''
}

export const photos = (sources: string[] = []): Photo[] => {
  const result = sources.flatMap((source): Photo[] => {
    if (isDirect(source)) return [{ src: source }]
    const target = normalize(source)
    const entry = byPath.get(target)
    if (entry) return [toPhoto(entry)]
    return entries.filter((item) => item.folder === target).map(toPhoto)
  })

  return result.filter((item, index) => result.findIndex((other) => other.src === item.src) === index)
}
