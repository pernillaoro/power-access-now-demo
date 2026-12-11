const num = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 0 })
const compact = new Intl.NumberFormat('en-GB', { notation: 'compact', maximumFractionDigits: 1 })
const month = new Intl.DateTimeFormat('en-GB', { month: 'short', year: 'numeric', timeZone: 'UTC' })

export const formatNumber = (n: number | null | undefined) => (n == null ? '–' : num.format(n))

/** 135913870 kWh -> "135.9 GWh" */
export function formatEnergy(kwh: number | null | undefined): string {
  if (kwh == null) return '–'
  if (Math.abs(kwh) >= 1e6) return `${compact.format(kwh / 1e6)} GWh`
  if (Math.abs(kwh) >= 1e3) return `${compact.format(kwh / 1e3)} MWh`
  return `${num.format(kwh)} kWh`
}

/** "2026-12-01" -> "Dec 2026" */
export const formatMonth = (period: string | null | undefined) =>
  period ? month.format(new Date(`${period}T00:00:00Z`)) : '–'
