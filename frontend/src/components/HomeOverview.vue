<script setup lang="ts">
import type { LocalRoute } from '../api'
import { useHomeDemStatus } from '../homeDemStatus'
import terrainHero from '../assets/home-terrain-hero-v2.png'
const props = defineProps<{ active?: boolean; route: LocalRoute | null; loading: boolean; error: string }>()
const demState = useHomeDemStatus(() => !!props.active)
const demStatus = {
  checking: '正在核对本地 DEM',
  registered: '已登记本地 DEM',
  missing: '暂无本地 DEM',
  unknown: '暂无法核对本地 DEM',
}
const emit = defineEmits<{ import: []; continue: []; navigate: [page: string] }>()
function number(value: number | null | undefined, digits = 0) {
  return typeof value === 'number' && Number.isFinite(value) ? value.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits }) : '暂无数据'
}
</script>

<template>
  <main
    class="home-overview"
    aria-label="HikingGIS 首页"
  >
    <section class="home-landscape">
      <img
        class="home-terrain"
        :src="terrainHero"
        alt=""
        width="1536"
        height="1024"
        fetchpriority="high"
      >
      <div class="home-content">
        <h2>读懂起伏，<br>探索每一段山路。</h2>
        <p class="home-description">
          从一份 GPX 记录出发，查看真实路线、高程与坡度。在地图上读懂山地，逐步探索遥感与三维空间。
        </p>
        <button
          class="home-import"
          :disabled="loading"
          @click="emit('import')"
        >
          <svg
            width="21"
            height="21"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.7"
            aria-hidden="true"
          ><path d="M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5" /></svg>
          {{ loading ? '正在读取 GPX…' : route ? '更换 GPX 路线' : '导入 GPX 路线' }}
        </button>
        <p class="home-file-hint">
          支持 .gpx，最大 10 MB。轨迹仅发送到本机服务。
        </p>
        <p
          v-if="error"
          class="home-error"
          role="alert"
        >
          {{ error }}
        </p>
      </div>
    </section>
    <section
      class="home-workspace"
      aria-labelledby="home-workspace-title"
    >
      <div class="home-workspace-heading">
        <h2 id="home-workspace-title">
          路线与空间工作台
        </h2><p>从当前记录继续探索</p>
      </div>
      <div class="home-workspace-grid">
        <article
          class="home-route-card"
          aria-label="当前 GPX 路线"
        >
          <div class="home-card-heading">
            <h3>当前路线</h3><span class="home-status">{{ route ? '已导入' : '待导入' }}</span>
          </div>
          <template v-if="route">
            <h4 class="home-route-name">
              {{ route.name || '未命名 GPX 路线' }}
            </h4>
            <dl class="home-route-metrics">
              <div><dt>路线里程</dt><dd>{{ number(route.analysis.distance_m / 1000, 2) }} <small>km</small></dd></div>
              <div><dt>累计爬升</dt><dd>{{ number(route.analysis.ascent_m) }} <small v-if="route.analysis.ascent_m !== null && Number.isFinite(route.analysis.ascent_m)">m</small></dd></div>
              <div><dt>轨迹点</dt><dd>{{ number(route.point_count) }} <small>个</small></dd></div>
              <div><dt>轨迹分段</dt><dd>{{ number(route.segments.length) }} <small>段</small></dd></div>
            </dl>
            <p class="home-route-source">
              距离与爬升来自当前 GPX 分析，保留独立轨迹段。
            </p>
            <div class="home-route-actions">
              <button
                class="home-import"
                :disabled="loading"
                @click="emit('continue')"
              >
                继续路线分析
              </button>
            </div>
          </template>
          <div
            v-else
            class="home-route-empty"
          >
            <svg
              width="64"
              height="48"
              viewBox="0 0 64 48"
              fill="none"
              stroke="currentColor"
              stroke-width="1.5"
              aria-hidden="true"
            ><path d="m4 40 18-28 11 17 9-13 18 24H4Z" /><path d="m17 20 5 4 5-4m10 3 5 4 5-4" /><path
              d="M27 40c-6-9 21-4 15-13"
              stroke-dasharray="3 3"
            /></svg>
            <h4>还没有导入路线</h4><p>选择自己的 GPX，查看里程、爬升和沿途高程变化。</p>
          </div>
        </article>
        <article class="home-module-card home-scene-card">
          <div
            class="home-module-visual"
            aria-hidden="true"
          >
            <svg
              viewBox="0 0 240 100"
              fill="none"
            ><path
              d="m20 78 48-55 38 29 41-40 72 68-104 18Z"
              fill="#D8E4D9"
            /><path
              d="m20 78 48-55 38 29 41-40 72 68-104 18ZM68 23l11 61 27-32 9 46 32-86 19 73 53-5M20 78l59 6 36 14 51-13M106 52l60 33"
              stroke="#6F917E"
              stroke-width="1.3"
            /></svg>
          </div>
          <div class="home-card-heading">
            <h3>三维场景</h3><span class="home-status">本地三维</span>
          </div>
          <p>查看路线剖面、DEM 地形和本地影像。</p><button
            class="home-module-link"
            @click="emit('navigate', '三维场景')"
          >
            打开三维场景 <span aria-hidden="true">↗</span>
          </button>
        </article>
        <article class="home-module-card home-imagery-card">
          <div
            class="home-module-visual"
            aria-hidden="true"
          >
            <svg
              viewBox="0 0 240 100"
              fill="none"
            ><path
              d="m35 51 85-31 85 31-85 32Z"
              fill="#DCE6D4"
            /><path
              d="m35 64 85 32 85-32M35 51l85 32 85-32M35 38l85-31 85 31-85 32Z"
              stroke="#8CA382"
              stroke-width="1.3"
            /><path
              d="m71 25 84 32m-56-42 85 31M67 50l84-32m-56 42 84-32"
              stroke="#ADC1A4"
            /></svg>
          </div>
          <div class="home-card-heading">
            <h3>遥感数据</h3><span class="home-status">本地影像库</span>
          </div>
          <p>预览已有影像，或手动导入 GeoTIFF。在线下载需单独授权。</p><button
            class="home-module-link"
            type="button"
            @click="emit('navigate', '遥感数据')"
          >
            打开遥感数据 <span aria-hidden="true">↗</span>
          </button>
        </article>
        <article
          class="home-module-card home-compact-card"
          aria-labelledby="home-landscape-analysis"
        >
          <div class="home-card-heading">
            <h3 id="home-landscape-analysis">
              景观分析
            </h3><span
              class="home-status"
              role="status"
            >{{ demStatus[demState] }}</span>
          </div>
          <p>查看地形因子、视域与路线周边统计。数据是否可用由景观页核验。</p>
          <button
            class="home-module-link"
            type="button"
            @click="emit('navigate', '景观分析')"
          >
            打开景观分析
          </button>
        </article>
        <article class="home-module-card home-compact-card">
          <div class="home-card-heading">
            <h3>成果导出</h3><span class="home-status">尚未开放</span>
          </div><p>分析成果的统一导出尚未开放。</p><button
            class="home-module-link"
            disabled
          >
            暂不可用
          </button>
        </article>
      </div>
    </section>
  </main>
</template>

<style scoped>
.home-overview{--home-ink:#203e33;--home-muted:#52695e;--home-surface:#f8fbf8;--home-action:#315e4c;color:var(--home-ink);position:relative;isolation:isolate;overflow:hidden;padding:20px 28px 32px;max-width:none;margin:0 auto}
.home-landscape{position:relative;isolation:isolate;min-height:350px;overflow:hidden;border-radius:18px;background:transparent}.home-terrain{position:absolute;z-index:-2;inset:0;width:100%;height:100%;object-fit:cover;object-position:center top;pointer-events:none}.home-landscape::before{content:"";position:absolute;z-index:-1;inset:0;background:linear-gradient(180deg,transparent 67%,#edf3efa8 100%),linear-gradient(90deg,#edf3efff 0%,#edf3efeb 25%,#edf3ef8a 44%,#edf3ef00 68%);pointer-events:none}.home-content{position:relative;width:min(54%,650px);padding:38px 0 34px clamp(28px,4vw,60px)}.home-content h2{font-size:clamp(30px,3.1vw,46px);font-weight:650;line-height:1.4;letter-spacing:.01em;margin:0 0 16px;text-wrap:balance}.home-description{max-width:31em;font-size:14px;line-height:1.9;color:var(--home-muted);margin-bottom:22px}
.home-import{display:inline-flex;align-items:center;justify-content:center;gap:9px;min-height:46px;padding:11px 19px;background:var(--home-action);color:#fff;border-color:var(--home-action);border-radius:8px;font-weight:600}.home-import:hover{background:#264b3c}.home-file-hint{color:var(--home-muted);font-size:12px;margin:12px 0 0;line-height:1.7}.home-error{color:#8a3b27;background:#fff5ef;border:1px solid #e7b6a4;padding:10px 12px;border-radius:8px;font-size:13px;margin:14px 20px 0 0}.home-art-caption{position:absolute;right:16px;bottom:12px;padding:3px 7px;border-radius:4px;background:#edf3efc9;color:#425d4e;font-size:10px}
.home-workspace{margin-top:26px}.home-workspace-heading{display:flex;align-items:baseline;gap:16px;margin-bottom:14px}.home-workspace-heading h2{font-size:19px;margin:0;font-weight:650}.home-workspace-heading p{font-size:12px;color:var(--home-muted);margin:0}.home-workspace-grid{display:grid;grid-template-columns:minmax(300px,1.25fr) minmax(0,1fr) minmax(0,1fr);grid-template-rows:minmax(216px,auto) minmax(142px,auto);gap:16px}
.home-route-card{grid-row:1/3;background:var(--home-surface);border:1px solid #c9dbcd;border-radius:16px;padding:24px;min-width:0;display:flex;flex-direction:column}.home-card-heading{display:flex;justify-content:space-between;align-items:center;gap:8px}.home-card-heading h3{font-size:16px;margin:0;font-weight:650}.home-status{font-size:10px;color:#52695e;white-space:nowrap;padding:3px 7px;border:1px solid #d5dfd6;border-radius:5px;line-height:1.5}.home-route-name{font-size:20px;line-height:1.45;overflow-wrap:anywhere;margin:20px 0}.home-route-metrics{display:grid;grid-template-columns:1fr 1fr;gap:19px 24px;margin:0}.home-route-metrics div{min-width:0}.home-route-metrics dt{font-size:12px;color:var(--home-muted);margin-bottom:6px}.home-route-metrics dd{font-size:25px;line-height:1.4;font-weight:600;font-variant-numeric:tabular-nums;margin:0;overflow-wrap:anywhere}.home-route-metrics small{font-size:12px;font-weight:400}.home-route-source{font-size:11px;color:var(--home-muted);margin:22px 0 16px;line-height:1.7}.home-route-actions{display:flex;gap:10px;margin-top:auto;flex-wrap:wrap}.home-route-actions button{font-size:12px;min-height:44px}.home-secondary{background:transparent;border-color:#c6d7c9}
.home-route-empty{display:flex;flex:1;align-items:flex-start;flex-direction:column;justify-content:center;padding-top:24px}.home-route-empty>svg{color:#7c9c86;margin-bottom:18px}.home-route-empty h4{font-size:19px;margin:0 0 10px}.home-route-empty p{font-size:13px;color:var(--home-muted);line-height:1.8;margin-bottom:24px;max-width:25em}
.home-module-card{position:relative;background:#f7faf7;border:1px solid #d8e2d9;border-radius:12px;padding:20px;min-width:0;overflow:hidden;display:flex;flex-direction:column}.home-module-card>p{font-size:12px;color:var(--home-muted);line-height:1.7;max-width:25em;margin:10px 0 12px}.home-module-visual{height:70px;margin:-6px 0 10px;display:flex;justify-content:flex-end}.home-module-visual svg{height:100%;width:180px}.home-scene-card{background:#e9f0eb}.home-imagery-card{background:#eef2e9}.home-module-link{display:flex;justify-content:space-between;align-items:center;align-self:stretch;text-align:left;border:0;border-top:1px solid #d6e1d8;border-radius:0;margin-top:auto;background:transparent;padding:10px 0 0;font-size:12px;min-height:36px;color:#315e4c}.home-module-link:not(:disabled):hover{background:transparent;color:#1d4432;text-decoration:underline}.home-module-link:disabled{opacity:1;color:#6a7d72;cursor:default;background:transparent}.home-compact-card{padding:18px 20px}.home-compact-card>p{margin-bottom:8px}.home-compact-card .home-card-heading h3{font-size:14px}
@media(max-width:1100px){.home-overview{padding:16px}.home-content{width:59%;padding-left:28px}.home-workspace-grid{grid-template-columns:minmax(270px,1.15fr) minmax(0,1fr) minmax(0,1fr);gap:12px}.home-route-card{padding:20px}.home-module-card{padding:16px}.home-card-heading{flex-wrap:wrap}.home-status{font-size:10px}.home-route-metrics{gap:18px 12px}}
@media(max-width:800px){.home-workspace-grid{grid-template-columns:repeat(2,minmax(0,1fr));grid-template-rows:auto}.home-route-card{grid-row:auto;grid-column:1/-1}.home-route-metrics{grid-template-columns:repeat(4,minmax(0,1fr))}.home-route-actions{margin-top:0}.home-module-card{min-height:170px}.home-compact-card{min-height:135px}}
@media(max-width:560px){.home-overview{padding:12px}.home-landscape{min-height:0;border-radius:14px}.home-terrain{object-position:64% center;opacity:.58}.home-landscape::before{background:linear-gradient(180deg,transparent 67%,#edf3efa8 100%),linear-gradient(90deg,#edf3eff5,#edf3efb0 65%,#edf3ef55)}.home-content{width:100%;padding:32px 22px 38px}.home-content h2{font-size:31px}.home-description{font-size:13px;max-width:28em}.home-file-hint{font-size:11px}.home-art-caption{right:10px;bottom:8px;font-size:9px}.home-workspace-heading{display:block;margin-bottom:14px}.home-workspace-heading h2{font-size:18px}.home-workspace-heading p{margin-top:5px}.home-workspace-grid{grid-template-columns:1fr;gap:12px}.home-route-card{padding:20px;grid-column:auto}.home-route-metrics{grid-template-columns:1fr 1fr}.home-module-card{min-height:210px;padding:20px}.home-compact-card{min-height:140px}.home-card-heading{flex-wrap:nowrap}.home-workspace{margin-top:22px}.home-module-link{min-height:44px}}

/* Header height follows App's ResizeObserver, including wrapped navigation. */
.home-overview { padding: 0; background: #edf3ef; }
.home-landscape {
  display: flex;
  align-items: center;
  min-height: calc(100dvh - var(--header-height, 76px));
  border-radius: 0;
}
.home-terrain { object-position: 62% 44%; }
.home-workspace { max-width: 1444px; margin: 0 auto; padding: 28px clamp(16px, 4vw, 56px) 42px; }
.home-workspace .home-status { font-size: 12px; }
.home-workspace .home-module-link { font-size: 14px; }
@media(min-width: 801px) {
  .home-content { width: min(52%, 850px); padding: 32px 24px 48px max(6vw, (100vw - 1332px) / 2); }
  .home-content h2 { font-size: clamp(36px, 3.4vw, 62px); line-height: 1.25; }
  .home-description { font-size: 16px; max-width: 30em; }
}
@media(min-width: 1700px) {
  .home-content { width: 54%; }
}
</style>
