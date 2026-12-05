import { describe, expect, it } from 'vitest'
import type { Viewer } from 'cesium'
import { createDrapedRouteLayer } from './drapedRouteLayer'

describe('贴地路线图层', () => {
  it('保留分段并独立控制路线和端点，销毁后移除全部实体', () => {
    const entities: Array<{ show: boolean }> = []
    const viewer = {
      isDestroyed: () => false,
      scene: { requestRender: () => {} },
      entities: {
        add: () => { const entity = { show: true }; entities.push(entity); return entity },
        remove: (entity: { show: boolean }) => { const index = entities.indexOf(entity); if (index >= 0) entities.splice(index, 1); return index >= 0 },
      },
    } as unknown as Viewer
    const layer = createDrapedRouteLayer(viewer, {
      segments: [{ segment_index: 0, coordinates: [[1, 1, 0], [1.1, 1, 1]] }, { segment_index: 1, coordinates: [[1.2, 1, 2], [1.3, 1, 3]] }],
      start: [1, 1, 0], end: [1.3, 1, 3],
    })
    expect(entities).toHaveLength(4)
    layer.setRouteVisible(false)
    expect(entities.map(entity => entity.show)).toEqual([false, false, true, true])
    layer.setStartVisible(false)
    expect(entities.map(entity => entity.show)).toEqual([false, false, false, true])
    layer.dispose()
    expect(entities).toHaveLength(0)
    layer.dispose()
  })
})
