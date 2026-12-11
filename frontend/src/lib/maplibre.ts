// MapLibre 6 finds its worker with `new URL('./maplibre-gl-worker.mjs', import.meta.url)`
// at runtime, which bundlers can't see, so the worker would 404 and the basemap
// stay black. Import the worker's URL explicitly so Vite ships it, and hand it over.
import * as maplibregl from 'maplibre-gl'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'

maplibregl.setWorkerUrl(workerUrl)

// Passed to <Map mapLib>, so the map uses this same configured instance
// (in dev, Vite can otherwise pre-bundle a second copy inside react-map-gl).
export { maplibregl }
