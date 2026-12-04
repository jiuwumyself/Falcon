<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  Server, Globe, Boxes, Activity, CalendarClock, Database, Radar, TerminalSquare,
  ArrowUpRight, RefreshCw,
} from 'lucide-vue-next'
import SSection from '../ui/SSection.vue'
import SButton from '../ui/SButton.vue'
import { settingsApi, relTime, fmtTime, type Overview } from '@/lib/settingsApi'
import { toastError } from '../ui/toast'

const emit = defineEmits<{ go: [section: string] }>()
const router = useRouter()
const data = ref<Overview | null>(null)
const loading = ref(false)

async function load() {
  loading.value = true
  try { data.value = await settingsApi.overview() } catch (e) { toastError(e, '加载概览失败') }
  finally { loading.value = false }
}
onMounted(load)

const lg = computed(() => data.value?.load_generators)
const online = computed(() => (lg.value?.by_status.idle ?? 0) + (lg.value?.by_status.busy ?? 0))

const cards = computed(() => {
  const d = data.value
  if (!d) return []
  return [
    { key: 'load-generators', icon: Server, label: '在线压力机', value: `${online.value}`, sub: `共 ${d.load_generators.total} 台 · 可用并发 ${d.load_generators.online_capacity.toLocaleString()}`, tone: online.value ? 'ok' : 'warn' },
    { key: 'environments', icon: Globe, label: '压测环境', value: `${d.environments}`, sub: 'hosts 映射在压测时注入', tone: 'plain' },
    { key: 'services', icon: Boxes, label: '被压测服务', value: `${d.services}`, sub: 'Grafana / Pinpoint 接入', tone: 'plain' },
    { key: 'schedules', icon: CalendarClock, label: '定时任务', value: `${d.schedules.enabled}`, sub: `启用 / 共 ${d.schedules.total} 个`, tone: 'plain' },
  ]
})

const integrations = computed(() => {
  const i = data.value?.integrations
  if (!i) return []
  return [
    { icon: Database, name: 'InfluxDB 实时指标', on: i.backend_listener, hint: 'Backend Listener 注入' },
    { icon: Radar, name: 'Pinpoint 链路追踪', on: i.pinpoint, hint: '慢调用自动采集' },
    { icon: TerminalSquare, name: 'Arthas 在线诊断', on: i.arthas, hint: 'zapp-server 终端' },
    { icon: Activity, name: 'Prometheus 数据源', on: (data.value?.prometheus_sources.enabled ?? 0) > 0, hint: `${data.value?.prometheus_sources.enabled ?? 0} 个启用` },
  ]
})

const STATUS: Record<string, { label: string; cls: string }> = {
  success: { label: '成功', cls: 'text-emerald-600 dark:text-emerald-400 bg-emerald-500/12' },
  failed: { label: '失败', cls: 'text-red-600 dark:text-red-400 bg-red-500/12' },
  running: { label: '运行中', cls: 'text-blue-600 dark:text-blue-400 bg-blue-500/12' },
  cancelled: { label: '已取消', cls: 'text-fg-2 bg-surface-2' },
  timeout: { label: '超时', cls: 'text-amber-600 dark:text-amber-400 bg-amber-500/12' },
  pending: { label: '待执行', cls: 'text-fg-2 bg-surface-2' },
  pre_checking: { label: '检测中', cls: 'text-blue-600 dark:text-blue-400 bg-blue-500/12' },
  pre_check_failed: { label: '检测失败', cls: 'text-red-600 dark:text-red-400 bg-red-500/12' },
  cancelling: { label: '停止中', cls: 'text-amber-600 dark:text-amber-400 bg-amber-500/12' },
}
const statusOf = (s: string) => STATUS[s] ?? { label: s, cls: 'text-fg-2 bg-surface-2' }
</script>

<template>
  <SSection title="总览" desc="平台资源与外部集成的健康状态，点击卡片进入对应设置。">
    <template #actions>
      <SButton variant="ghost" size="sm" :loading="loading" @click="load">
        <RefreshCw v-if="!loading" :size="14" />刷新
      </SButton>
    </template>

    <div v-if="!data" class="grid grid-cols-4 gap-4">
      <div v-for="i in 4" :key="i" class="h-[118px] rounded-2xl bg-surface-1 border border-line animate-pulse" />
    </div>

    <template v-else>
      <div class="grid grid-cols-2 xl:grid-cols-4 gap-4">
        <button
          v-for="c in cards" :key="c.key"
          class="group text-left p-5 rounded-2xl bg-surface-1 border border-line hover:border-line-strong hover:bg-surface-2 transition-colors cursor-pointer"
          @click="emit('go', c.key)"
        >
          <div class="flex items-center justify-between">
            <span class="text-caption text-fg-2">{{ c.label }}</span>
            <component :is="c.icon" :size="16" class="text-fg-3 group-hover:text-primary transition-colors" />
          </div>
          <div class="mt-2 flex items-baseline gap-2">
            <span class="text-[30px] leading-none font-semibold tracking-tight text-fg-1 tabular-nums">{{ c.value }}</span>
            <span v-if="c.tone === 'warn'" class="text-tiny px-1.5 py-0.5 rounded-md bg-amber-500/15 text-amber-600 dark:text-amber-400">无在线</span>
          </div>
          <p class="mt-2 text-tiny text-fg-3 truncate">{{ c.sub }}</p>
        </button>
      </div>

      <div class="mt-6 grid grid-cols-1 xl:grid-cols-5 gap-4">
        <!-- 集成状态 -->
        <div class="xl:col-span-2 rounded-2xl bg-surface-1 border border-line p-5">
          <div class="flex items-center justify-between mb-4">
            <h3 class="text-body font-semibold text-fg-1">外部集成</h3>
            <button class="text-caption text-primary hover:underline cursor-pointer" @click="emit('go', 'integrations')">配置</button>
          </div>
          <ul class="space-y-1">
            <li v-for="it in integrations" :key="it.name" class="flex items-center gap-3 py-2">
              <div class="w-8 h-8 rounded-lg bg-surface-2 flex items-center justify-center shrink-0">
                <component :is="it.icon" :size="15" class="text-fg-2" />
              </div>
              <div class="flex-1 min-w-0">
                <p class="text-body text-fg-1">{{ it.name }}</p>
                <p class="text-tiny text-fg-3">{{ it.hint }}</p>
              </div>
              <span
                class="inline-flex items-center gap-1.5 text-tiny px-2 py-0.5 rounded-full"
                :class="it.on ? 'bg-emerald-500/12 text-emerald-600 dark:text-emerald-400' : 'bg-surface-2 text-fg-3'"
              >
                <span class="w-1.5 h-1.5 rounded-full" :class="it.on ? 'bg-emerald-500' : 'bg-fg-4'" />
                {{ it.on ? '已启用' : '未启用' }}
              </span>
            </li>
          </ul>
        </div>

        <!-- 最近压测 -->
        <div class="xl:col-span-3 rounded-2xl bg-surface-1 border border-line p-5">
          <div class="flex items-center justify-between mb-3">
            <h3 class="text-body font-semibold text-fg-1">最近压测</h3>
            <span class="text-tiny text-fg-3">最近 6 次</span>
          </div>
          <p v-if="!data.recent_runs.length" class="py-8 text-center text-caption text-fg-3">还没有压测记录</p>
          <ul v-else class="divide-y divide-line">
            <li
              v-for="r in data.recent_runs" :key="r.run_id"
              class="group flex items-center gap-3 py-2.5 cursor-pointer"
              @click="router.push(`/performance/tasks?id=${r.task_id}&step=execute`)"
            >
              <span class="text-tiny px-2 py-0.5 rounded-md shrink-0 font-medium" :class="statusOf(r.status).cls">{{ statusOf(r.status).label }}</span>
              <span class="flex-1 min-w-0 truncate text-body text-fg-1 group-hover:text-primary transition-colors">{{ r.task_title }}</span>
              <span class="text-caption text-fg-2 tabular-nums shrink-0">{{ r.virtual_users }} VU</span>
              <span class="text-caption text-fg-3 w-[84px] text-right shrink-0" :title="fmtTime(r.created_at)">{{ relTime(r.created_at) }}</span>
              <ArrowUpRight :size="14" class="text-fg-4 group-hover:text-primary shrink-0" />
            </li>
          </ul>
        </div>
      </div>

      <div v-if="data.schedules.upcoming.length" class="mt-4 rounded-2xl bg-surface-1 border border-line p-5">
        <h3 class="text-body font-semibold text-fg-1 mb-3">即将执行</h3>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="s in data.schedules.upcoming" :key="s.id"
            class="flex items-center gap-2.5 px-3 py-2 rounded-xl bg-surface-2 border border-line hover:border-line-strong cursor-pointer"
            @click="emit('go', 'schedules')"
          >
            <CalendarClock :size="14" class="text-primary" />
            <span class="text-caption text-fg-1">{{ s.name }}</span>
            <span class="text-tiny text-fg-3">{{ fmtTime(s.next_run_at) }} · {{ relTime(s.next_run_at) }}</span>
          </button>
        </div>
      </div>
    </template>
  </SSection>
</template>
