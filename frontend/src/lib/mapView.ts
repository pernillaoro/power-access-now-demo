// Map positions: presets and fly-to transitions.
import { FlyToInterpolator, type MapViewState } from '@deck.gl/core'

export const PRESETS = {
  sweden: { longitude: 15.2, latitude: 58.9, zoom: 5.2, pitch: 0, bearing: 0 },
  stockholm: { longitude: 17.95, latitude: 59.36, zoom: 9.2, pitch: 0, bearing: 0 },
} satisfies Record<string, MapViewState>

export type Preset = keyof typeof PRESETS

/** A view to move to; a new object each time so the map moves even to the same place. */
export const flyTo = (v: Omit<MapViewState, 'pitch' | 'bearing'>): MapViewState => ({
  pitch: 0,
  bearing: 0,
  ...v,
  transitionDuration: 900,
  transitionInterpolator: new FlyToInterpolator(),
})
