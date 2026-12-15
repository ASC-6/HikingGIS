/** Numeric inputs can produce numbers or empty strings; zero is a valid coordinate. */
export function parseQueryCoordinates(longitude: string | number, latitude: string | number): [number, number] | null {
  if (!String(longitude).trim() || !String(latitude).trim()) return null
  const lon = Number(longitude), lat = Number(latitude)
  return Number.isFinite(lon) && Number.isFinite(lat) && Math.abs(lon) <= 180 && Math.abs(lat) <= 90 ? [lon, lat] : null
}
