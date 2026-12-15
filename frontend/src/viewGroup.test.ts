import { describe, expect, it } from 'vitest'
import { combine, type Plan, sequential } from './viewGroup'
import type { LandscapeViewshed } from './api'
const plan:Plan={dataset_id:'d',source_sha256:'ok',source:'fake',license:'fixture',algorithm:'test',persisted:false,
  horizontal_crs:'EPSG:4326',vertical_datum:'test',width:5,height:1,transform:[1,0,0,0,-1,1],
  bounds_wgs84:{west:0,south:0,east:5,north:1},areas:[[10,20,30,40,50]],budget:10,observers:[[0,0,1],[0,1,1]]}
const params={radius_m:500,observer_height_m:1.7,target_height_m:0,dataset_id:'d'}
const views: LandscapeViewshed[]=[[1,0,1,0,-2],[0,1,1,0,1]].map((cells,i)=>({...plan,parameters:params,
  cells:[cells],area_m2:{visible_m2:0,hidden_m2:0,unknown_m2:0,valid_m2:0},limitations:'test',observer_cell:[0,i]}))
const points=[{longitude:0,latitude:0},{longitude:1,latitude:0}]
describe('共同有效范围',()=>{
  it('区分零、未知、顺序新增和交换',()=>{
    const s=combine(plan,views)
    expect(s.cells).toEqual([[1,1,2,0,-2]])
    expect([s.common,s.union,s.intersection,s.excluded]).toEqual([100,60,30,50])
    expect(s.visible).toEqual([40,50])
    expect(s.extra).toEqual([40,20])
    expect(s.counts).toEqual([40,30,30])
    const swapped=combine({...plan,observers:[...plan.observers].reverse()},[...views].reverse())
    expect(swapped.cells).toEqual(s.cells)
    expect(swapped.extra).toEqual([50,10])
  })
  it('拒绝错源、错网格、空交集及超额',()=>{
    for(const patch of [{source_sha256:'new'},{vertical_datum:'other'},{height:3},{horizontal_crs:'unknown'},{transform:[1,0,1,0,-1,1]}]){
      expect(()=>combine(plan,[views[0],{...views[1],...patch} as LandscapeViewshed])).toThrow()
    }
    expect(()=>combine(plan,[views[0],{...views[1],cells:[[-1,-1,-1,-1,-1]]}])).toThrow('不可比')
    expect(()=>combine({...plan,budget:60001},views)).toThrow()
  })
  it('取消和晚到响应丢弃，失败不返回部分成果',async()=>{
    let calls=0
    expect(await sequential(plan,points,params,()=>!calls,()=>{},async()=>views[calls++])).toBeUndefined()
    expect(calls).toBe(1)
    await expect(sequential(plan,points,params,()=>true,()=>{},async p=>{
      if(p.longitude===1) throw new Error('超时')
      return views[0]
    })).rejects.toThrow('超时')
  })
})
