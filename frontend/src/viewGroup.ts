import type { LandscapeGrid, LandscapeViewshed } from './api'
import { northUpGrid } from './landscapeLayers'

export interface Plan extends LandscapeGrid {
  budget: number
  observers: [number,number,number][]
  areas: number[][]
}
export type Point = {longitude:number;latitude:number}
export type Parameters = {dataset_id:string; observer_height_m:number; target_height_m:number; radius_m:number}
export function checkGrid(plan:Plan,v:LandscapeViewshed,i:number) {
  const observer = plan.observers[i]
  northUpGrid(v,v.cells)
  if(v.dataset_id!==plan.dataset_id || !plan.source_sha256 || v.source_sha256!==plan.source_sha256 ||
      v.horizontal_crs!==plan.horizontal_crs || v.vertical_datum!==plan.vertical_datum ||
      v.width!==plan.width || v.height!==plan.height || v.transform.some((n,j)=>n!==plan.transform[j]) ||
      v.observer_cell[0]!==observer[0] || v.observer_cell[1]!==observer[1])
    throw new Error('地表来源、观察点或格网已改变，本组已作废。')
}
export function combine(plan:Plan, views:LandscapeViewshed[]) {
  if(views.length!==plan.observers.length || views.length<2 || views.length>5 || plan.budget>60000 ||
     plan.width*plan.height>200000) throw new Error('点数或预算无效。')
  northUpGrid(plan,plan.areas)
  views.forEach((view,i)=>checkGrid(plan,view,i))
  const visible=views.map(()=>0), extra=views.map(()=>0)
  const counts=Array<number>(views.length+1).fill(0)
  let common=0,excluded=0,outside=0,unknown=0,union=0
  const cells=plan.areas.map((row,r)=>row.map((area,c)=>{
    if(!Number.isFinite(area)||area<=0) throw new Error('面积权重异常。')
    const flags=views.map(v=>v.cells[r][c])
    if(flags.some(v=>![-2,-1,0,1].includes(v))) throw new Error('分类编码异常。')
    if(flags.includes(-1)){outside+=area;excluded+=area;return -1}
    if(flags.includes(-2)){unknown+=area;excluded+=area;return -2}
    common+=area
    let count=0
    for(let i=0;i<flags.length;i++) if(flags[i]){
      visible[i]+=area
      if(!count){extra[i]+=area;union+=area}
      count++
    }
    counts[count]+=area
    return count
  }))
  if(!common)throw new Error('共同有效范围为空，不可比。请选更近的点或增大半径。')
  return {cells,common,excluded,outside,unknown,visible,extra,union,intersection:counts[views.length],counts}
}
export async function sequential(plan:Plan,points:Point[],params:Parameters,live:()=>boolean,
  step:(index:number)=>void,compute:(p:Parameters & Point)=>Promise<LandscapeViewshed>){
  if(points.length!==plan.observers.length||plan.budget>60000) throw new Error('预算或点数不匹配。')
  const views:LandscapeViewshed[]=[]
  for(const p of points){
    if(!live())return
    step(views.length+1)
    const view=await compute({...params,...p})
    if(!live())return
    checkGrid(plan,view,views.length)
    const actual=view.parameters as Parameters
    if (params.observer_height_m!==actual.observer_height_m || params.target_height_m!==actual.target_height_m ||
        params.radius_m!==actual.radius_m)throw new Error('视域参数不一致。')
    views.push(view)
  }
  return {views,plan,summary:combine(plan,views)}
}
export const frequencyColors=['#535563','#4a82b5','#239574','#d1b233','#dc7529','#962956']
export function frequencyRaster(view:Omit<LandscapeViewshed,'area_m2'>,n:number){
  const bounds=northUpGrid(view,view.cells)
  const canvas=document.createElement('canvas')
  canvas.width=view.width
  canvas.height=view.height
  const ctx=canvas.getContext('2d')
  if(!ctx)throw new Error('无法绘制频次图。')
  const image=ctx.createImageData(view.width,view.height)
  const legend=frequencyColors.slice(0,n+1).map((color,i)=>({color,label:i+' 点可见'}))
  const palette=legend.map(l=>[1,3,5].map(i=>parseInt(l.color.slice(i,i+2),16)))
  view.cells.forEach((row,r)=>row.forEach((v,c)=>{
    if(v>=0)image.data.set([...palette[v],255],(r*view.width+c)*4)
  }))
  ctx.putImageData(image,0,0)
  legend.push({color:'transparent',label:'未知及域外透明'})
  return {bounds,canvas,legend,note:'数字为能看到该像元的观察点数。0 表示均不可见。未知及共同域外透明。'}
}
