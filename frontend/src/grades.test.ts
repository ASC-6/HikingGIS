import { expect, it } from 'vitest'
import { grades } from './grades'
const pt = (distance_m:number, slope_pct:number|null, segment_index=0, elevation_m:number|null=1) =>
  ({ distance_m, slope_pct, segment_index, elevation_m, lat:0, lon:0 })
it('uses each interval once regardless of density and excludes equality',()=>{
  for(const extra of [[],[pt(10,15),pt(20,15)]]) {
    const g=grades([pt(0,null),...extra,pt(30,15),pt(40,25),pt(60,-20),pt(65,0)],15)
    expect(g.valid).toBe(65)
    expect(g.up.mean).toBe(17.5)
    expect(g.down.mean).toBe(20)
    expect(g.up.steep).toBe(10)
    expect(g.up.longest?.from).toBe(30)
    expect(g.down.steep).toBe(20)
  }
})
it('breaks on missing data, hidden gaps and boundaries',()=>{
  const g=grades([pt(0,null),pt(10,20),pt(20,20),pt(20,null,1),pt(30,30,1),
    {...pt(35,40,1),gap:true},pt(40,20,1),pt(45,null,1,null),pt(50,20,1)],15)
  expect(g.valid).toBe(35)
  expect(g.up.longest).toEqual({from:0,to:20,length:20,segment:0})
  expect(g.down.mean).toBeNull()
  expect(g.complete).toBe(false)
  expect(grades([pt(0,null),pt(2,null)],15).valid).toBe(0)
})
