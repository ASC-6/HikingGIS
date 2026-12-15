<script setup lang="ts">
import { ref, shallowRef, watch, onBeforeUnmount } from 'vue'
import { analyzeLandscapeViewshed, type LandscapeViewshed } from '../api'
import { sequential, type Point } from '../viewGroup'
import { planViews } from '../api'
import WorkbenchCard from './WorkbenchCard.vue'
const props=defineProps<{ dataset:string|null; hash:string|null; chunked:boolean; picking:boolean; track:string|null }>()
const emit=defineEmits<{pick:[enabled:boolean]; display:[value:LandscapeViewshed|null]; landscape:[]}>()
const eye=ref(1.7),target=ref(0),radius=ref(500)
const point=ref<{longitude:number;latitude:number}|null>(null)
const busy=ref(false),message=ref('')
const result=shallowRef<LandscapeViewshed|null>(null)
const multi=ref(false),points=ref<Point[]>([]),active=ref(-1),draining=ref(false)
const group=shallowRef<Awaited<ReturnType<typeof sequential>>>()
const letter=(i:number)=>'ABCDE'[i]
const area=(n:number)=>n.toLocaleString('zh-CN',{maximumFractionDigits:1})
function choose(i:number){
  const set=group.value
  if(!set)return
  active.value=i
  const base=set.views[Math.max(i,0)]
  result.value=i<0?{...base,cells:set.summary.cells,observers:set.plan.observers}:base
  emit('display',result.value)
}
function switchMode(){
  reset()
  radius.value=500
  multi.value=!multi.value
  message.value=''
}
function drop(i:number){
  points.value.splice(i,1)
  invalidate('已移除，请重新确认计算。')
}
async function compare(){
  if(!props.dataset || !props.hash || points.value.length<2 || busy.value || draining.value)return
  invalidate('正在核验来源、像元和整组预算…')
  const ticket=version,live=()=>ticket===version
  busy.value=true
  draining.value=true
  const pending=points.value.slice()
  const params={dataset_id:props.dataset,radius_m:radius.value,observer_height_m:eye.value,target_height_m:target.value}
  try{
    const plan=await planViews({dataset_id:props.dataset,source_sha256:props.hash,radius_m:radius.value,points:pending})
    if(!live())return
    if(plan.dataset_id!==props.dataset || plan.source_sha256!==props.hash)throw new Error('DEM 来源已改变。')
    const data=await sequential(plan,pending,params,live,
      i=>{message.value='计算中 '+i+' / '+pending.length+' · '+plan.budget+' 个候选像元'},
      p=>analyzeLandscapeViewshed(p,true))
    if(data && live()){
      group.value=data
      message.value='临时比较 · '+plan.budget+' 个候选像元'
      choose(-1)
    }
  }catch(error){
    if(live()) invalidate(error instanceof Error?error.message:'本组计算失败，请重试。')
  }finally{
    draining.value=false
    if(live())busy.value=false
  }
}
let version=0
function invalidate(note=''){
  version++
  busy.value=false
  if(result.value) emit('display',null)
  result.value=null
  group.value=undefined
  message.value=note
}
function cancel(){
  if (!props.picking && !busy.value) return false
  emit('pick',false)
  invalidate('已停止等待。本机已开始的计算可能仍在进行。')
  return true
}
function pick(p?:{lon:number;lat:number}){
  if(!p){message.value='未命中地表，请重选。';return}
  emit('pick',false)
  if(multi.value){
    if(points.value.length>=5)return
    points.value.push({longitude:p.lon,latitude:p.lat})
    invalidate('已选 '+letter(points.value.length-1)+'，确认时检查重复像元。')
    return
  }
  point.value={longitude:p.lon,latitude:p.lat}
  invalidate('观察点已选，计算时将吸附到像元中心。')
}
function reset(){
  const changed = !!(props.picking || point.value || points.value.length || result.value || busy.value)
  emit('pick',false)
  points.value=[]
  point.value=null
  invalidate(changed ? '已清除之前的观察点与视域。' : '')
}
watch(()=>[props.dataset,props.hash,props.track],reset)
watch([eye,target,radius],()=>invalidate('参数已改变，请重新计算。'))
onBeforeUnmount(()=>{version++})
defineExpose({pick,cancel,reset})
async function run(){
  if(!props.dataset || busy.value)return
  if(![eye.value,target.value,radius.value].every(Number.isFinite) || eye.value<0 || eye.value>100 || target.value<0 || target.value>100 || radius.value<=0 || radius.value>5000){
    message.value='高度须为 0–100 m，半径须大于 0 且不超过 5000 m。'
    return
  }
  if(multi.value){await compare();return}
  if(!point.value)return
  invalidate('正在计算单点视域…')
  const ticket=version
  busy.value=true
  try{
    const view=await analyzeLandscapeViewshed({...point.value,dataset_id:props.dataset,observer_height_m:eye.value,target_height_m:target.value,radius_m:radius.value})
    if(ticket!==version)return
    if(view.source_sha256!==props.hash || view.dataset_id!==props.dataset)throw new Error('来源已改变，请重新加载 DEM。')
    result.value=view
    message.value='临时结果 · 未保存'
    emit('display',view)
  }catch(error){
    if(ticket===version) message.value=error instanceof Error?error.message:'计算失败，请重试。'
  }finally{ if(ticket===version)busy.value=false }
}
</script>
<template>
  <WorkbenchCard
    title="地形视域"
    static-section
  >
    <div class="view-tool">
      <p v-if="!dataset || chunked">
        {{ chunked?'分块地表无法贴视域纹理。':'请先加载本地 DEM。' }}
      </p>
      <template v-else>
        <button
          class="switch-mode"
          :disabled="busy || picking || draining"
          @click="switchMode"
        >
          {{ multi?'返回单点视域':'多点视域对比' }}
        </button>
        <p v-if="multi">
          依次选 2–5 点，共用参数，累计最多 6 万候选像元。点击下方点号可移除。
        </p>
        <div v-if="multi">
          <button
            v-for="(_,i) in points"
            :key="i"
            class="remove-view"
            :disabled="busy||picking"
            @click="drop(i)"
          >
            {{ letter(i) }} ×
          </button>
        </div>
        <div class="params">
          <label>观察高 m<input
            v-model.number="eye"
            type="number"
            min="0"
            max="100"
            step="0.1"
          ></label>
          <label>目标高 m<input
            v-model.number="target"
            type="number"
            min="0"
            max="100"
            step="0.1"
          ></label>
          <label>半径 m<select
            v-if="multi"
            v-model.number="radius"
          ><option :value="500">500</option><option :value="1000">1000</option></select><input
            v-else
            v-model.number="radius"
            type="number"
            min="1"
            max="5000"
          ></label>
        </div>
        <button
          v-if="picking||busy"
          @click="cancel"
        >
          取消 · Esc
        </button>
        <button
          v-else
          class="pick-view"
          :disabled="draining || (multi && points.length>=5)"
          @click="emit('pick',true)"
        >
          {{ multi?'添加观察点':point?'重选观察点':'选择观察点' }}
        </button>
        <button
          class="gis-primary run-view"
          :disabled="(multi?points.length<2:!point)||busy||picking||draining"
          @click="run"
        >
          {{ multi?'确认对比':'计算视域' }}
        </button>
        <p role="status">
          {{ picking?'在地表点击观察点':message }}
        </p>
        <template v-if="result">
          <template v-if="group">
            <div class="switches">
              <button
                :aria-pressed="active===-1"
                @click="choose(-1)"
              >
                频次
              </button>
              <button
                v-for="(_,i) in group.views"
                :key="i"
                :aria-pressed="active===i"
                @click="choose(i)"
              >
                {{ letter(i) }}
              </button>
            </div>
            <div class="common">
              共同有效 {{ area(group.summary.common) }} m² · 联合可视 {{ area(group.summary.union) }} m² · 全部可见 {{ area(group.summary.intersection) }} m²
            </div>
            <table>
              <thead><tr><th>点</th><th>共同域可视 m²</th><th>按序新增 m²</th></tr></thead>
              <tbody>
                <tr
                  v-for="(v,i) in group.summary.visible"
                  :key="i"
                >
                  <th>{{ letter(i) }}</th><td>{{ area(v) }}</td><td>{{ area(group.summary.extra[i]) }}</td>
                </tr>
              </tbody>
            </table>
            <p>剔除 {{ area(group.summary.excluded) }} m²，含共同半径外 {{ area(group.summary.outside) }} m²、域内未知 {{ area(group.summary.unknown) }} m²。频次统计可见点数，与客流无关。</p>
          </template>
          <p
            v-if="!group||active>=0"
            class="areas"
          >
            自身有效域 · 可视 {{ result.area_m2.visible_m2.toFixed(0) }} m² · 不可视 {{ result.area_m2.hidden_m2.toFixed(0) }} m² · 未知 {{ result.area_m2.unknown_m2.toFixed(0) }} m²
          </p>
          <slot />
          <p>{{ result.limitations }}</p>
        </template>
      </template>
      <button @click="emit('landscape')">
        转到二维景观分析
      </button>
    </div>
  </WorkbenchCard>
</template>
<style scoped>
.params { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:6px; margin-bottom:8px }
.switches button[aria-pressed=true] { background:#215841; color:white }
.common { font-weight:650; color:#20563d }
table { width:100%; text-align:right; font-variant-numeric:tabular-nums; }
td,th { border-bottom:1px solid #dbe6dd; padding:3px; }
.params select,.params input { width:100%; padding:6px; margin-top:3px; border:1px solid #b9c9bf; border-radius:5px }
.view-tool { font-size:13px; line-height:1.55 }
.view-tool button { margin:0 6px 5px 0 }
.areas { font-variant-numeric:tabular-nums; font-weight:600 }
</style>
