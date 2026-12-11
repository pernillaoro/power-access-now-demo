/** News signals on the map (backend app/news). */
export const NEWS_COLOR: [number, number, number] = [244, 114, 182]

const AVAILABILITY: Record<string, string> = {
  konkurs: 'Bankruptcy',
  nedlaggning: 'Closing down',
  neddragning: 'Cutting back',
  till_salu: 'For sale',
  ledig: 'Vacant',
  nyproduktion: 'New build',
  omstart: 'Restarting (capacity likely taken)',
}
export const availabilityText = (a: string) => AVAILABILITY[a] ?? a
