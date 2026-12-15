export type Rect = { left: number; top: number; right: number; bottom: number }
export type Point = { x: number; y: number }
export function extremaPlacement(frame: Rect, viewport: Rect, anchor: Point, other: Point | undefined, size: { width: number; height: number }) {
  const values = [frame.left, frame.top, frame.right, frame.bottom, viewport.left, viewport.top, viewport.right, viewport.bottom, anchor.x, anchor.y, size.width, size.height]
  if (!values.every(Number.isFinite) || size.width <= 0 || size.height <= 0 || viewport.right <= viewport.left || viewport.bottom <= viewport.top) return null
  const width = Math.min(size.width, viewport.right - viewport.left), height = Math.min(size.height, viewport.bottom - viewport.top)
  const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(v, b))
  const fitX = (x: number) => clamp(x, viewport.left, viewport.right - width)
  const fitY = (y: number) => clamp(y, viewport.top, viewport.bottom - height)
  const candidates = [
    { x: anchor.x + 18, y: anchor.y - height / 2 }, { x: anchor.x - width - 18, y: anchor.y - height / 2 },
    { x: anchor.x - width / 2, y: anchor.y - height - 18 }, { x: anchor.x - width / 2, y: anchor.y + 18 },
  ].map(p => ({ x: fitX(p.x), y: fitY(p.y) }))
  const covers = (p: Point, target: Point) => target.x >= p.x - 14 && target.x <= p.x + width + 14 && target.y >= p.y - 14 && target.y <= p.y + height + 14
  const insideFrame = (p: Point) => p.x >= frame.left && p.x + width <= frame.right && p.y >= frame.top && p.y + height <= frame.bottom
  const valid = candidates.filter(p => insideFrame(p) && !covers(p, anchor) && (!other || !covers(p, other)))
  if (valid.length) return { ...valid.sort((a, b) => Math.hypot(a.x - anchor.x, a.y - anchor.y) - Math.hypot(b.x - anchor.x, b.y - anchor.y))[0], fallback: false }
  // Below the chart, or above if there is no room below. The frame grows to
  // provide a stable reserved area; the viewport still constrains the card.
  return { x: fitX(frame.left), y: fitY(frame.bottom + 8), fallback: true }
}
