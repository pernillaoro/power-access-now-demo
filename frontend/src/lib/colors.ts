// Colours for the "grid control room" theme.
// The score scale is viridis: sequential, colour-blind safe and readable on dark maps.
export type RGB = [number, number, number]

const VIRIDIS: RGB[] = [
  [68, 1, 84],
  [59, 82, 139],
  [33, 145, 140],
  [94, 201, 98],
  [253, 231, 37],
]

export const ACCENT: RGB = [0, 224, 255] // electric cyan, for highlights
export const SELECTED: RGB = [255, 255, 255]
export const BELOW_THRESHOLD: RGB = [70, 78, 88] // muted grey: doesn't meet the threshold
export const NO_DATA: RGB = [42, 48, 56] // darker grey: unknown

/** Colour for a 0–100 score, interpolated along viridis. */
export function scoreColor(score: number | null | undefined): RGB {
  if (score == null || Number.isNaN(score)) return NO_DATA
  const t = Math.min(1, Math.max(0, score / 100)) * (VIRIDIS.length - 1)
  const i = Math.min(VIRIDIS.length - 2, Math.floor(t))
  const f = t - i
  const [a, b] = [VIRIDIS[i], VIRIDIS[i + 1]]
  return [0, 1, 2].map((k) => Math.round(a[k] + (b[k] - a[k]) * f)) as RGB
}

export const css = ([r, g, b]: RGB, alpha = 1) => `rgba(${r}, ${g}, ${b}, ${alpha})`

/** CSS gradient of the score scale, for legends and bars. */
export const SCORE_GRADIENT = `linear-gradient(to right, ${VIRIDIS.map((c) => css(c)).join(', ')})`
