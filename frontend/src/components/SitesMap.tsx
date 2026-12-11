import { useState } from 'react'
import DeckGL from '@deck.gl/react'
import type { MapViewState, PickingInfo } from '@deck.gl/core'
import { ScatterplotLayer, TextLayer } from '@deck.gl/layers'
import { Map } from 'react-map-gl/maplibre'
import { maplibregl } from '../lib/maplibre'
import type { NewsSignal, OtherPoint } from '../lib/api'
import { NEWS_COLOR, availabilityText } from '../lib/news'
import type { Preset } from '../lib/mapView'
import { ACCENT, SELECTED } from '../lib/colors'
import { ASSUMPTION, PRIORITY, STATUS_TEXT, powerFigures, priority, siteColor, type ColorBy, powerScale, sitePlace, siteTitle, type RankedSite } from '../lib/sites'

const BASEMAP = 'https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json'

interface Props {
  items: RankedSite[]
  selectedId: number | null
  onSelect: (id: number | null) => void
  view: MapViewState
  preset: Preset | null
  onPreset: (p: Preset) => void
  colorBy: ColorBy
  /** Stored sites without power info, drawn as small grey dots underneath (empty = hidden). */
  others: OtherPoint[]
  /** News signals with coordinates (empty = hidden). */
  news: NewsSignal[]
  selectedNewsId: number | null
  onSelectNews: (id: number | null) => void
}

type Placed = NewsSignal & { lat: number; lon: number }
const NEWS_RADIUS: Record<NewsSignal['level'], number> = { High: 11, Medium: 9, Low: 7 }

const OTHER_COLOR: [number, number, number] = [140, 150, 160]

// Dot area grows with the stated power (log scale: 20 kW … 150 MW).
const radius = (r: RankedSite) => 5 + 2.4 * Math.log10(1 + powerScale(r.site))

export function SitesMap({ items, selectedId, onSelect, view, preset, onPreset, colorBy, others, news, selectedNewsId, onSelectNews }: Props) {
  const [zoom, setZoom] = useState(view.zoom)
  const labelled = declutter(
    items.filter((r) => (r.rank != null && r.rank <= 5) || r.site.id === selectedId),
    zoom,
    selectedId,
  )
  const triggers = [selectedId]

  const layers = [
    new ScatterplotLayer<OtherPoint>({
      id: 'others',
      data: others,
      pickable: true,
      autoHighlight: true,
      highlightColor: [255, 255, 255, 120],
      getPosition: (o) => [o.lon, o.lat],
      getRadius: (o) => (o.id === selectedId ? 6 : 3),
      radiusUnits: 'pixels',
      getFillColor: (o) => (o.id === selectedId ? [...SELECTED, 255] : [...OTHER_COLOR, 170]),
      updateTriggers: { getRadius: triggers, getFillColor: triggers },
    }),
    new ScatterplotLayer<RankedSite>({
      id: 'sites-glow',
      data: items,
      getPosition: (r) => [r.site.lon, r.site.lat],
      getRadius: (r) => radius(r) * 2.2,
      radiusUnits: 'pixels',
      getFillColor: (r) => [...siteColor(r.site, colorBy), 40],
      updateTriggers: { getFillColor: [colorBy] },
    }),
    new ScatterplotLayer<RankedSite>({
      id: 'sites',
      data: items,
      pickable: true,
      autoHighlight: true,
      highlightColor: [255, 255, 255, 90],
      getPosition: (r) => [r.site.lon, r.site.lat],
      getRadius: radius,
      radiusUnits: 'pixels',
      getFillColor: (r) => [...siteColor(r.site, colorBy), 235],
      stroked: true,
      // White = selected, cyan = expansion mentioned.
      getLineColor: (r) =>
        r.site.id === selectedId ? [...SELECTED, 255] : r.site.power.expansion_mentioned ? [...ACCENT, 255] : [7, 9, 13, 230],
      getLineWidth: (r) => (r.site.id === selectedId ? 3 : r.site.power.expansion_mentioned ? 2.5 : 1),
      lineWidthUnits: 'pixels',
      updateTriggers: { getFillColor: [colorBy], getLineColor: triggers, getLineWidth: triggers },
    }),
    new ScatterplotLayer<Placed>({
      id: 'news',
      data: news.filter((n): n is Placed => n.lat != null && n.lon != null),
      pickable: true,
      autoHighlight: true,
      highlightColor: [255, 255, 255, 90],
      getPosition: (n) => [n.lon, n.lat],
      getRadius: (n) => NEWS_RADIUS[n.level] + (n.id === selectedNewsId ? 3 : 0),
      radiusUnits: 'pixels',
      getFillColor: [...NEWS_COLOR, 60],
      stroked: true,
      getLineColor: (n) => (n.id === selectedNewsId ? [...SELECTED, 255] : [...NEWS_COLOR, 255]),
      getLineWidth: (n) => (n.id === selectedNewsId ? 3.5 : 2.5),
      lineWidthUnits: 'pixels',
      updateTriggers: { getRadius: [selectedNewsId], getLineColor: [selectedNewsId], getLineWidth: [selectedNewsId] },
    }),
    new TextLayer<RankedSite>({
      id: 'labels',
      data: labelled,
      getPosition: (r) => [r.site.lon, r.site.lat],
      getText: (r) => `${r.rank != null ? `${r.rank}  ` : ''}${siteTitle(r.site)}`,
      characterSet: 'auto', // å, ä, ö
      getSize: 15,
      getColor: [255, 255, 255, 255],
      getPixelOffset: (r) => [0, -radius(r) - 14],
      fontFamily: 'Inter, "Segoe UI", system-ui, sans-serif',
      fontWeight: 600,
      fontSettings: { sdf: true },
      outlineWidth: 4,
      outlineColor: [7, 9, 13, 255],
      updateTriggers: { getText: [items] },
    }),
  ]

  const getTooltip = ({ object }: PickingInfo<RankedSite | OtherPoint | Placed>) => {
    if (!object) return null
    if ('availability' in object) {
      return {
        html:
          `<b>${escapeHtml(object.name)}</b> <span style="color:#9aa7b4">${escapeHtml(object.place)}</span><br/>` +
          `<span style="color:#f472b6">${object.origin === 'bolagsverket' ? 'Register' : 'News'}: ${escapeHtml(availabilityText(object.availability))}</span>` +
          `<span style="color:#9aa7b4"> · ${object.level} lead · not verified</span>`,
        style: TOOLTIP_STYLE,
      }
    }
    if (!('site' in object)) {
      return {
        html:
          `<b>${escapeHtml(object.label || 'Address not given')}</b><br/>` +
          `<span style="color:#9aa7b4">${object.m2 ? `${Math.round(object.m2).toLocaleString('en-GB')} m² · ` : ''}No power information</span>`,
        style: TOOLTIP_STYLE,
      }
    }
    const s = object.site
    return {
      html:
        `<b>${escapeHtml(siteTitle(s))}</b> <span style="color:#9aa7b4">${escapeHtml(sitePlace(s))}</span><br/>` +
        powerTooltip(s),
      style: TOOLTIP_STYLE,
    }
  }

  return (
    <div className="absolute inset-0">
      <DeckGL
        initialViewState={view}
        controller={{ doubleClickZoom: false }}
        layers={layers}
        getTooltip={getTooltip}
        getCursor={({ isHovering }) => (isHovering ? 'pointer' : 'grab')}
        onViewStateChange={({ viewState }) => {
          const z = Math.round((viewState as MapViewState).zoom * 2) / 2 // re-check labels every half zoom level
          if (z !== zoom) setZoom(z)
        }}
        onClick={({ object }) => {
          const o = object as RankedSite | OtherPoint | Placed | undefined
          if (o && 'availability' in o) {
            onSelect(null)
            onSelectNews(o.id)
            return
          }
          onSelectNews(null)
          onSelect(o ? ('site' in o ? o.site.id : o.id) : null)
        }}
      >
        <Map mapLib={maplibregl} mapStyle={BASEMAP} attributionControl={false} />
      </DeckGL>

      <div className="absolute right-4 top-4 flex overflow-hidden rounded-lg border border-ink-600 bg-ink-800/90 text-sm shadow-xl backdrop-blur">
        {(['sweden', 'stockholm'] as const).map((p) => (
          <button
            key={p}
            type="button"
            onClick={() => onPreset(p)}
            className={`px-3 py-1.5 font-medium ${preset === p ? 'bg-accent/15 text-accent' : 'text-muted hover:text-fg'}`}
          >
            {p === 'sweden' ? 'All Sweden' : 'Stockholm'}
          </button>
        ))}
      </div>
    </div>
  )
}

/**
 * Drop labels that would overlap a more important one on screen at this zoom
 * (selected site first, then by rank). Web Mercator: 512 px per 360° at zoom 0.
 */
function declutter(rs: RankedSite[], zoom: number, selectedId: number | null): RankedSite[] {
  const pxPerDeg = (512 * 2 ** zoom) / 360
  const order = [...rs].sort(
    (a, b) => Number(b.site.id === selectedId) - Number(a.site.id === selectedId) || (a.rank ?? 99) - (b.rank ?? 99),
  )
  const kept: RankedSite[] = []
  for (const r of order) {
    const clash = kept.some((k) => {
      const dx = Math.abs(r.site.lon - k.site.lon) * pxPerDeg
      const dy = (Math.abs(r.site.lat - k.site.lat) * pxPerDeg) / Math.cos((r.site.lat * Math.PI) / 180)
      return dx < 170 && dy < 22
    })
    if (!clash) kept.push(r)
  }
  return kept
}

function powerTooltip(s: RankedSite['site']): string {
  const f = powerFigures(s)
  if (!f) return '<span style="color:#9aa7b4">No size given</span>'
  return (
    `<b>${escapeHtml(f.kwLabel)}</b> · ${escapeHtml(f.ampLabel)}<br/>` +
    `<span style="color:#9aa7b4">${escapeHtml(STATUS_TEXT[f.status])}<br/>` +
    `${escapeHtml(PRIORITY[priority(s)].label)} · ≈ = converted at ${ASSUMPTION}</span>`
  )
}

const TOOLTIP_STYLE = { background: '#11161d', color: '#eef3f8', border: '1px solid #263040', borderRadius: '6px', fontSize: '14px', padding: '8px 10px' }

function escapeHtml(s: string) {
  return s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`)
}
