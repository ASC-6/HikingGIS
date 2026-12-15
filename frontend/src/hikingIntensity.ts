export function hikingIntensity(ascentM: number | null | undefined, distanceM: number | null | undefined) {
  if (typeof ascentM !== 'number' || typeof distanceM !== 'number'
    || !Number.isFinite(ascentM) || !Number.isFinite(distanceM) || ascentM < 0 || distanceM < 0) return null
  const ascentKm = ascentM / 1000
  const distanceKm = distanceM / 1000
  const index = 10 * ascentKm + distanceKm
  if (!Number.isFinite(index)) return null
  return { index, ascentKm, distanceKm, level: index < 20 ? '轻松' : index < 70 ? '中等强度' : '高强度' }
}

// Equal category bands; the unbounded last interval approaches the right edge.
export function intensityPosition(index: number): number | null {
  if (!Number.isFinite(index) || index < 0) return null
  if (index < 20) return index / 20 / 3
  if (index < 70) return (1 + (index - 20) / 50) / 3
  return 1 - (1 / 3) / (1 + (index - 70) / 50)
}
