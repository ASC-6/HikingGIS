import { Cartographic, Math as CesiumMath } from 'cesium'
import { describe, expect, it } from 'vitest'
import { advanceFlightDistance, createFlightPath, DEFAULT_FLIGHT_HEIGHT, easeFlightHeight, flightDistanceForVertex, flightFrame, followFlightCamera } from './sceneFlight'
import type { SceneRouteModel, SceneRouteRun } from './sceneRouteModel'

const model = (runs: SceneRouteRun[], reference = false): SceneRouteModel => ({
  reference, runs, bounds: { west: 10, east: 11, south: 20, north: 21 },
  matchProfile: () => undefined, profileFromRun: () => undefined,
})
const run = (runIndex: number, segmentIndex: number, lon: number, distances: number[]): SceneRouteRun => ({
  runIndex, segmentIndex, segmentDistancesM: distances, vertexProfiles: [],
  coordinates: distances.map((_, index) => [lon + index * .0001, 20, 100]),
})

describe('沿线飞行', () => {
  it('只累积各连续线段的水平里程，在 NoData 及原始分段边界跳过空隙', () => {
    const path = createFlightPath(model([run(0, 0, 10, [0, 20]), run(1, 0, 10.1, [60, 80]), run(2, 1, 10.2, [0, 25])]), [])!
    expect(path.total).toBe(65)
    expect(flightFrame(path, 19.9).runIndex).toBe(0)
    const atHole = flightFrame(path, 20)
    expect(atHole.runIndex).toBe(1)
    expect(atHole.profileDistance).toBe(60)
    expect(CesiumMath.toDegrees(Cartographic.fromCartesian(atHole.position).longitude)).toBeCloseTo(10.1)
    expect(flightFrame(path, 40).segmentIndex).toBe(1)
    expect(flightFrame(path, flightDistanceForVertex(path, 1, 1)!).runIndex).toBe(1)
  })
  it('按时间与倍率推进，朝向取同段前后窗口平均方向', () => {
    expect([1, 2, 4].map(speed => advanceFlightDistance(0, 2, speed as 1 | 2 | 4))).toEqual([40, 80, 160])
    const bend = run(0, 0, 10, [0, 20, 40])
    bend.coordinates[2] = [10.0001, 20.0001, 100]
    const path = createFlightPath(model([bend]), [])!
    const before = flightFrame(path, 19).heading, after = flightFrame(path, 21).heading
    expect(before).toBeGreaterThan(.5)
    expect(before).toBeLessThan(1)
    expect(Math.abs(before - after)).toBeLessThan(.1)
  })
  it('150 m 跟随档从同一连续贴地子段的后方取参考高程，断段不跨借', () => {
    const bend = run(0, 0, 10, [0, 50, 100])
    bend.coordinates[1][2] = 150
    const other = run(1, 0, 10.01, [200, 300])
    other.coordinates[0][2] = 300
    const path = createFlightPath(model([bend, other]), [])!
    const start = followFlightCamera(path, 0, DEFAULT_FLIGHT_HEIGHT)
    expect(Cartographic.fromCartesian(start.destination).height).toBeCloseTo(250, 4)
    const atBreak = followFlightCamera(path, 100, 80)
    expect(Cartographic.fromCartesian(atBreak.destination).height).toBeCloseTo(380, 4)
    expect(CesiumMath.toDegrees(Cartographic.fromCartesian(atBreak.destination).longitude)).toBeCloseTo(10.01, 6)
    expect(Number.isFinite(atBreak.orientation.heading)).toBe(true)
    expect(atBreak.orientation.pitch).toBeGreaterThanOrEqual(-1.05)
    expect(start.orientation.pitch).toBeLessThanOrEqual(-.52)
    expect(start.orientation.pitch).toBeGreaterThanOrEqual(-1.05)
    expect(easeFlightHeight(150, 250, .1)).toBe(165)
    expect(easeFlightHeight(244, 250, .1)).toBe(250)
    expect(easeFlightHeight(150, 80, 30)).toBe(135)
  })
  it('无 DEM 或没有有效里程时禁用飞行', () => {
    expect(createFlightPath(model([run(0, 0, 10, [0, 20])], true), [])).toBeUndefined()
    expect(createFlightPath(model([run(0, 0, 10, [0])]), [])).toBeUndefined()
  })
})
