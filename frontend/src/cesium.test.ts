import { describe, expect, it } from 'vitest'
import { Cartesian3, Color, Entity } from 'cesium'

describe('Cesium 轨迹材质', () => {
  it('接受橙色轨迹材质', () => {
    const entity = new Entity({
      polyline: {
        positions: [Cartesian3.fromDegrees(114.15, 27.45), Cartesian3.fromDegrees(114.16, 27.46)],
        width: 3,
        material: Color.ORANGE,
      },
    })
    expect(entity.polyline?.material).toBeDefined()
  })
})
