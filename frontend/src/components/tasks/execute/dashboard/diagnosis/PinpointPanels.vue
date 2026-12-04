<script setup lang="ts">
// Pinpoint 诊断区块：Transactions / Top Exceptions / 慢URL / Active Threads / DataSource / Arthas。
import { computed, ref } from 'vue'
import { Activity, AlertTriangle, Timer, Cpu, Database, MemoryStick } from 'lucide-vue-next'
import ArthasPanel from './ArthasPanel.vue'
import type { DiagnosisResponse } from '@/types/task'

const props = defineProps<{ data: DiagnosisResponse | null; runId?: string | null; isDark: boolean }>()
const d = (l: string, dk: string) => (props.isDark ? dk : l)
const card = computed(() => ({
  background: props.isDark ? 'rgba(255,255,255,0.02)' : 'rgba(255,255,255,0.8)',
  border: `1px solid ${props.isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)'}`,
}))

const tx = computed(() => props.data?.transactions)
const histMax = computed(() => Math.max(1, ...(tx.value?.histogram || []).map((h) => h.count)))
const histColor = (label: string) =>
  label === '错误' ? '#ef4444' : label === '>5s' ? '#d85a30' : label === '3~5s' ? '#ef9f27'
    : label === '1~3s' ? '#97c459' : '#1d9e75'

const exceptions = computed(() => props.data?.exceptions || [])
const errorUris = computed(() => props.data?.error_uris || [])
const uris = computed(() => props.data?.uri_stat || [])
const at = computed(() => props.data?.active_threads)
const ds = computed(() => props.data?.datasource)
const stripPkg = (s: string) => s.split('.').pop() || s
const fmtMs = (v: number) => (v >= 1000 ? (v / 1000).toFixed(2) + 's' : v.toFixed(0) + 'ms')

// ── JVM（Pinpoint inspector）：默认应用级；可在右上角切到单个 pod 看它的堆 / Old GC ──
const jvm = computed(() => props.data?.jvm)
const nonHeap = computed(() => jvm.value?.non_heap)
const threads = computed(() => jvm.value?.threads)
const loadedClass = computed(() => jvm.value?.loaded_class)
const byPod = computed(() => jvm.value?.by_pod || [])
const hasJvm = computed(() =>
  !!(jvm.value?.heap?.series?.length || threads.value?.last || loadedClass.value?.last || byPod.value.length))
const fmtBytes = (v: number) => {
  if (v >= 1073741824) return (v / 1073741824).toFixed(2) + 'G'
  if (v >= 1048576) return (v / 1048576).toFixed(0) + 'M'
  if (v >= 1024) return (v / 1024).toFixed(0) + 'K'
  return v.toFixed(0) + 'B'
}
const fmtNum = (v: number) => (v >= 1000 ? (v / 1000).toFixed(1) + 'k' : v.toFixed(0))

const selPod = ref('')   // '' = 全部（应用级）；否则 agent_id
const podOpt = computed(() => byPod.value.find((p) => p.agent_id === selPod.value))
// 堆 / Old GC 数据源：全部=应用级聚合，否则=选中 pod（agent 级）
const actHeap = computed(() => (selPod.value ? podOpt.value?.heap : jvm.value?.heap))
const actGc = computed(() => (selPod.value ? podOpt.value?.gc : jvm.value?.gc))
const podShort = (p: { pod: string; agent_name: string }) => {
  const parts = (p.pod || '').split('-')
  return parts.length > 2 ? parts[parts.length - 1] : (p.pod || p.agent_name)
}

const HEAP_W = 320, HEAP_H = 46
const heapRange = computed<[number, number]>(() => {
  const s = actHeap.value?.series
  if (!s || s.length < 2) return [0, 1]
  const ys = s.map((p) => p[1])
  let lo = Math.min(...ys), hi = Math.max(...ys)
  if (hi <= lo) hi = lo + 1
  const pad = (hi - lo) * 0.1
  return [lo - pad, hi + pad]
})
const heapPath = computed(() => {
  const s = actHeap.value?.series
  if (!s || s.length < 2) return ''
  const xs = s.map((p) => p[0])
  const xmin = Math.min(...xs), xr = (Math.max(...xs) - xmin) || 1
  const [lo, hi] = heapRange.value, span = (hi - lo) || 1
  return s.map((p, i) =>
    `${i === 0 ? 'M' : 'L'}${((p[0] - xmin) / xr * HEAP_W).toFixed(1)},${(HEAP_H - (p[1] - lo) / span * HEAP_H).toFixed(1)}`,
  ).join(' ')
})
</script>

<template>
  <div class="flex flex-col gap-3">
    <!-- 行1：Transactions + Top Exceptions -->
    <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
      <!-- Transactions -->
      <div class="rounded-xl p-3" :style="card">
        <div class="flex items-center gap-2 mb-2">
          <Activity :size="13" :color="'#0c447c'" />
          <span class="text-body font-medium" :style="{ color: d('rgba(0,0,0,0.8)', 'rgba(255,255,255,0.88)') }">Transactions</span>
          <span class="text-tiny px-1.5 py-0.5 rounded-md" :style="{ color: '#0c447c', background: d('#e6f1fb', 'rgba(59,130,246,0.14)') }">Pinpoint</span>
        </div>
        <div v-if="tx" class="flex gap-5 mb-3">
          <div><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">TPS</p><p class="text-[18px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">{{ tx.tps }}</p></div>
          <div><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">总请求</p><p class="text-[18px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">{{ tx.total.toLocaleString() }}</p></div>
          <div><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">错误率</p><p class="text-[18px] font-medium m-0" :style="{ color: tx.error_rate > 0 ? '#ef4444' : '#10b981' }">{{ tx.error_rate }}%</p></div>
          <div><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">均/峰延迟</p><p class="text-[18px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">{{ tx.avg_ms }}/{{ tx.max_ms }}ms</p></div>
        </div>
        <div v-if="tx" class="flex flex-col gap-1">
          <div v-for="h in tx.histogram" :key="h.label" class="flex items-center gap-1.5">
            <span class="text-tiny w-9" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">{{ h.label }}</span>
            <div class="flex-1 h-[7px] rounded" :style="{ background: d('rgba(0,0,0,0.05)', 'rgba(255,255,255,0.08)') }">
              <div class="h-full rounded" :style="{ width: (h.count / histMax * 100) + '%', background: histColor(h.label) }" />
            </div>
            <span class="text-tiny w-12 text-right tabular-nums" :style="{ color: d('rgba(0,0,0,0.74)', 'rgba(255,255,255,0.8)') }">{{ h.count.toLocaleString() }}</span>
          </div>
        </div>
        <p v-else class="text-caption py-3 text-center" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">无事务数据</p>
      </div>

      <!-- 错误：优先失败接口(uriStat.failureCount，普遍有数据)；异常堆栈(errors 模块)作补充 -->
      <div class="rounded-xl p-3" :style="card">
        <div class="flex items-center gap-2 mb-2">
          <AlertTriangle :size="13" :color="'#a32d2d'" />
          <span class="text-body font-medium" :style="{ color: d('rgba(0,0,0,0.8)', 'rgba(255,255,255,0.88)') }">{{ exceptions.length ? 'Top Exceptions' : '失败接口 · top ' + errorUris.length }}</span>
          <span v-if="!exceptions.length" class="text-tiny px-1.5 py-0.5 rounded-md" :style="{ color: '#0c447c', background: d('#e6f1fb', 'rgba(59,130,246,0.14)') }">UriStat</span>
        </div>
        <!-- 1) 有异常堆栈（errors 模块）→ 显示异常类 -->
        <div v-if="exceptions.length" class="flex flex-col gap-2">
          <div v-for="(e, i) in exceptions" :key="i" class="flex items-center gap-2">
            <AlertTriangle :size="13" :color="i === 0 ? '#ef4444' : '#f59e0b'" />
            <span class="flex-1 text-body truncate" :title="e.exception_class" :style="{ color: d('rgba(0,0,0,0.86)', 'rgba(255,255,255,0.92)') }">{{ stripPkg(e.exception_class) }}</span>
            <span class="text-body font-medium tabular-nums" :style="{ color: '#ef4444' }">×{{ e.count }}</span>
          </div>
        </div>
        <!-- 2) 否则用失败接口（HTTP 5xx/超时，uriStat.failureCount）-->
        <div v-else-if="errorUris.length" class="flex flex-col gap-1.5">
          <div v-for="(u, i) in errorUris" :key="i" class="flex items-center gap-2">
            <span class="w-1.5 h-1.5 rounded-full flex-shrink-0" style="background:#ef4444" />
            <span class="flex-1 text-body truncate" :title="u.uri" :style="{ color: d('rgba(0,0,0,0.86)', 'rgba(255,255,255,0.92)') }">{{ u.uri }}</span>
            <span class="text-body font-medium w-12 text-right tabular-nums" style="color:#ef4444">×{{ u.fail_count.toLocaleString() }}</span>
            <span class="text-caption w-12 text-right tabular-nums" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">{{ u.fail_rate }}%</span>
          </div>
        </div>
        <p v-else class="text-caption py-5 text-center" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">本时段无失败请求 🎉</p>
      </div>
    </div>

    <!-- 慢 URL -->
    <div class="rounded-xl p-3" :style="card">
      <div class="flex items-center gap-2 mb-2">
        <Timer :size="13" :color="'#0c447c'" />
        <span class="text-body font-medium" :style="{ color: d('rgba(0,0,0,0.8)', 'rgba(255,255,255,0.88)') }">慢 URL · top {{ uris.length }}</span>
        <span class="text-tiny px-1.5 py-0.5 rounded-md" :style="{ color: '#0c447c', background: d('#e6f1fb', 'rgba(59,130,246,0.14)') }">UriStat</span>
      </div>
      <div v-if="uris.length" class="flex flex-col gap-1.5">
        <div v-for="(u, i) in uris" :key="i" class="flex items-center gap-2">
          <span class="w-1.5 h-1.5 rounded-full flex-shrink-0" :style="{ background: u.avg_ms >= 1000 ? '#e24b4a' : u.avg_ms >= 300 ? '#ba7517' : '#1d9e75' }" />
          <span class="flex-1 text-body truncate" :title="u.uri" :style="{ color: d('rgba(0,0,0,0.86)', 'rgba(255,255,255,0.92)') }">{{ u.uri }}</span>
          <span class="text-body font-medium w-16 text-right tabular-nums" :style="{ color: u.avg_ms >= 1000 ? '#ef4444' : d('#1a1a2e', '#fff') }">{{ fmtMs(u.avg_ms) }}</span>
          <span class="text-caption w-12 text-right tabular-nums" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">{{ u.count.toLocaleString() }}</span>
        </div>
      </div>
      <p v-else class="text-caption py-3 text-center" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">无 URL 统计</p>
    </div>

    <!-- 行3：Active Threads + DataSource -->
    <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
      <div class="rounded-xl p-3" :style="card">
        <div class="flex items-center gap-2 mb-2">
          <Cpu :size="13" :color="'#806eb7'" />
          <span class="text-body font-medium" :style="{ color: d('rgba(0,0,0,0.8)', 'rgba(255,255,255,0.88)') }">Active Threads</span>
        </div>
        <p v-if="at" class="text-[20px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">
          {{ at.max }} <span class="text-body font-normal" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">峰值 · 均 {{ at.avg }} 活跃请求</span>
        </p>
        <p v-else class="text-caption py-2" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">无活跃线程数据</p>
      </div>
      <div class="rounded-xl p-3" :style="card">
        <div class="flex items-center gap-2 mb-2">
          <Database :size="13" :color="'#0f6e56'" />
          <span class="text-body font-medium" :style="{ color: d('rgba(0,0,0,0.8)', 'rgba(255,255,255,0.88)') }">DataSource 连接</span>
        </div>
        <p v-if="ds" class="text-[20px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">
          {{ ds.max }} <span class="text-body font-normal" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">峰值 · 均 {{ ds.avg }} 活跃连接</span>
        </p>
        <p v-else class="text-caption py-2" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">无连接池数据</p>
      </div>
    </div>

    <!-- JVM（Pinpoint inspector）：默认应用级；右上角下拉可切到单个 pod 看它的堆 / Old GC -->
    <div v-if="hasJvm" class="rounded-xl p-3" :style="card">
      <div class="flex items-center gap-2 mb-2 flex-wrap">
        <MemoryStick :size="13" :color="'#b45309'" />
        <span class="text-body font-medium" :style="{ color: d('rgba(0,0,0,0.8)', 'rgba(255,255,255,0.88)') }">JVM</span>
        <span class="text-tiny px-1.5 py-0.5 rounded-md" :style="{ color: '#0c447c', background: d('#e6f1fb', 'rgba(59,130,246,0.14)') }">Pinpoint</span>
        <span class="flex-1" />
        <!-- pod 选择器：全部（应用级）/ 点单个 pod -->
        <select v-if="byPod.length" v-model="selPod"
                class="text-caption px-2 py-1 rounded-md outline-none cursor-pointer max-w-[180px]"
                :style="{ background: d('rgba(0,0,0,0.04)', 'rgba(255,255,255,0.08)'), color: d('#1a1a2e', '#fff'), border: `1px solid ${d('rgba(0,0,0,0.1)', 'rgba(255,255,255,0.1)')}` }">
          <option value="" :style="{ background: d('#fff', '#1a2330') }">全部 · 应用级（{{ byPod.length }} pod）</option>
          <option v-for="p in byPod" :key="p.agent_id" :value="p.agent_id" :style="{ background: d('#fff', '#1a2330') }">{{ podShort(p) }}</option>
        </select>
      </div>
      <div class="flex gap-6 mb-2 flex-wrap">
        <div><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">{{ selPod ? 'Pod 堆峰值' : '堆内存峰值' }}</p><p class="text-[18px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">{{ actHeap ? fmtBytes(actHeap.max) : '—' }} <span class="text-caption font-normal" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">均 {{ actHeap ? fmtBytes(actHeap.avg) : '—' }}</span></p></div>
        <div v-if="!selPod"><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">Non-Heap</p><p class="text-[18px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">{{ nonHeap ? fmtBytes(nonHeap.max) : '—' }} <span class="text-caption font-normal" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">峰</span></p></div>
        <div v-if="!selPod"><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">线程数</p><p class="text-[18px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">{{ threads ? threads.max : '—' }} <span class="text-caption font-normal" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">峰 · 均 {{ threads ? threads.avg : '—' }}</span></p></div>
        <div v-if="!selPod"><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">类加载</p><p class="text-[18px] font-medium m-0" :style="{ color: d('#1a1a2e', '#fff') }">{{ loadedClass ? fmtNum(loadedClass.last) : '—' }}</p></div>
        <div><p class="text-caption m-0" :style="{ color: d('rgba(0,0,0,0.66)', 'rgba(255,255,255,0.72)') }">Old GC{{ selPod ? '（本 pod）' : '' }}</p><p class="text-[18px] font-medium m-0" :style="{ color: actGc && actGc.old_count > 0 ? '#f59e0b' : d('#1a1a2e', '#fff') }">{{ actGc ? actGc.old_count : '—' }} <span class="text-caption font-normal" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">{{ actGc ? '次 · ' + actGc.old_time_ms + 'ms' : '' }}</span></p></div>
      </div>
      <div v-if="heapPath">
        <div class="relative">
          <span class="absolute left-0 top-0 text-micro pointer-events-none" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">{{ fmtBytes(heapRange[1]) }}</span>
          <span class="absolute left-0 bottom-0 text-micro pointer-events-none" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">{{ fmtBytes(heapRange[0]) }}</span>
          <svg viewBox="0 0 320 46" preserveAspectRatio="none" class="w-full h-[52px] block">
            <path :d="heapPath" fill="none" stroke="#f59e0b" stroke-width="1.6" vector-effect="non-scaling-stroke" />
          </svg>
        </div>
        <p class="text-tiny mt-1" :style="{ color: d('rgba(0,0,0,0.62)', 'rgba(255,255,255,0.68)') }">{{ selPod && podOpt ? podShort(podOpt) + ' · ' : '' }}堆内存使用趋势（纵轴自适应区间，看 GC 涨落）</p>
      </div>
      <p v-else class="text-caption py-2" :style="{ color: d('rgba(0,0,0,0.58)', 'rgba(255,255,255,0.64)') }">该{{ selPod ? ' pod ' : '' }}此时段无堆时序点</p>
    </div>

    <!-- Arthas 智能诊断：命令速查 + 按诊断数据闪烁推荐 + 记录输出存库（供 Step 4）-->
    <ArthasPanel :data="data" :run-id="runId || null" :service="data?.service || ''" :is-dark="isDark" />
  </div>
</template>
