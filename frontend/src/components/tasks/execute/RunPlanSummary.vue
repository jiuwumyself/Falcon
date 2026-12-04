<script setup lang="ts">
import { computed, ref } from 'vue'
import { Layers, Users, Clock, Globe, FileSpreadsheet } from 'lucide-vue-next'
import type { Environment, Task, TaskRun } from '@/types/task'
import { plannedThreads, plannedDurationSec, formatDuration, hasOnlyArrivals, targetRps } from '@/lib/planSummary'
import { scenarioById, inferScenarioFromKind } from '@/components/tasks/configStageCtx'

const props = defineProps<{
  task: Task
  environment: Environment | null
  isDark: boolean
  // 嵌入到 RunControlBar 卡片内时不渲染外层卡片背景/边框，只渲染 chips
  embedded?: boolean
  // 当前选中的 run；优先用它的 thread_groups_config_snapshot 显示"当时配置"。
  // 没选 / 旧 run 没快照时回退到 task.thread_groups_config（当前配置）。
  selectedRun?: TaskRun | null
}>()

// 数据源切换：snapshot 优先，旧 run / 无 run 时回退当前 task 配置
const effectiveCfgs = computed(() => {
  const snap = props.selectedRun?.thread_groups_config_snapshot
  if (snap && snap.length > 0) return snap
  return props.task.thread_groups_config || []
})

const tgCount = computed(() => effectiveCfgs.value.length)
const threadsTotal = computed(() => plannedThreads(effectiveCfgs.value))
const durationSec = computed(() => plannedDurationSec(effectiveCfgs.value))
const onlyArrivals = computed(() => hasOnlyArrivals(effectiveCfgs.value))
const rpsTarget = computed(() => targetRps(effectiveCfgs.value))
const csvCount = computed(() => (props.task.csv_bindings || []).length)
// 「脚本/线程组配置已变化」提示已移出本行 —— 改由 ExecuteStage 顶部 banner 提醒
// （见 ExecuteStage selectedRunConfigChanged），避免撑满标签行。

const showTgPop = ref(false)

// 给 TG hover popover 用：每个 TG 解析出场景 dot + label
const tgDetails = computed(() =>
  effectiveCfgs.value.map((c) => {
    const sid = c.scenario || inferScenarioFromKind(c.kind)
    const sce = scenarioById(sid)
    return { path: c.path, label: sce.label, color: sce.color, kind: c.kind }
  }),
)

</script>

<template>
  <div
    v-if="tgCount > 0"
    :class="embedded
      ? 'flex flex-wrap items-center gap-x-3 gap-y-1.5 text-caption'
      : 'rounded-xl px-4 py-2.5 flex flex-wrap items-center gap-x-4 gap-y-2 text-body'"
    :style="embedded
      ? {}
      : {
          background: isDark ? 'rgba(255,255,255,0.025)' : 'rgba(255,255,255,0.76)',
          border: isDark ? '1px solid rgba(255,255,255,0.05)' : '1px solid rgba(0,0,0,0.04)',
        }"
  >
    <!-- 场景徽章已移除：场景在下方 Trends 的 TG 切换器已展示且可点 -->

    <!-- TG 数（hover 弹详情） -->
    <div
      class="relative inline-flex items-center gap-1.5 cursor-default"
      @mouseenter="showTgPop = true"
      @mouseleave="showTgPop = false"
    >
      <Layers :size="13" :color="isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.62)'" />
      <span :style="{ color: isDark ? 'rgba(255,255,255,0.92)' : 'rgba(0,0,0,0.83)' }">
        <b class="font-semibold">{{ tgCount }}</b> 个 TG
      </span>
      <div
        v-if="showTgPop"
        class="absolute left-0 top-full mt-2 z-30 min-w-[200px] rounded-lg p-2.5 shadow-xl"
        :style="{
          background: isDark ? 'rgba(20,20,30,0.97)' : 'rgba(255,255,255,0.98)',
          border: isDark ? '1px solid rgba(255,255,255,0.1)' : '1px solid rgba(0,0,0,0.1)',
          backdropFilter: 'blur(20px)',
        }"
      >
        <div
          class="text-tiny uppercase tracking-wider mb-1.5"
          :style="{ color: isDark ? 'rgba(255,255,255,0.64)' : 'rgba(0,0,0,0.58)' }"
        >启用的 ThreadGroup</div>
        <div
          v-for="tg in tgDetails"
          :key="tg.path"
          class="flex items-center gap-2 py-1 text-body"
        >
          <span class="w-1.5 h-1.5 rounded-full flex-shrink-0" :style="{ background: tg.color }" />
          <span class="font-mono text-caption"
                :style="{ color: isDark ? 'rgba(255,255,255,0.68)' : 'rgba(0,0,0,0.58)' }">
            {{ tg.path }}
          </span>
          <span :style="{ color: isDark ? 'rgba(255,255,255,0.92)' : 'rgba(0,0,0,0.83)' }">
            {{ tg.label }}
          </span>
        </div>
      </div>
    </div>

    <!-- 总线程数 -->
    <div class="inline-flex items-center gap-1.5">
      <Users :size="13" :color="isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.62)'" />
      <span :style="{ color: isDark ? 'rgba(255,255,255,0.92)' : 'rgba(0,0,0,0.83)' }">
        <template v-if="onlyArrivals">
          <b class="font-semibold">{{ rpsTarget ?? '?' }}</b>
          <span class="ml-1" :style="{ color: isDark ? 'rgba(255,255,255,0.68)' : 'rgba(0,0,0,0.62)' }">RPS</span>
        </template>
        <template v-else>
          <b class="font-semibold">{{ threadsTotal }}</b> VU
        </template>
      </span>
    </div>

    <!-- 总时长 -->
    <div class="inline-flex items-center gap-1.5">
      <Clock :size="13" :color="isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.62)'" />
      <span :style="{ color: isDark ? 'rgba(255,255,255,0.92)' : 'rgba(0,0,0,0.83)' }">
        <b class="font-semibold">{{ formatDuration(durationSec) }}</b>
      </span>
    </div>

    <!-- 环境 -->
    <div class="inline-flex items-center gap-1.5">
      <Globe :size="13" :color="isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.62)'" />
      <template v-if="environment">
        <span :style="{ color: isDark ? 'rgba(255,255,255,0.92)' : 'rgba(0,0,0,0.83)' }">
          <b class="font-semibold">{{ environment.name }}</b>
        </span>
      </template>
      <span v-else :style="{ color: isDark ? 'rgba(255,255,255,0.68)' : 'rgba(0,0,0,0.62)' }">
        无环境
      </span>
    </div>

    <!-- CSV 绑定数 -->
    <div class="inline-flex items-center gap-1.5">
      <FileSpreadsheet :size="13" :color="isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.62)'" />
      <span :style="{ color: isDark ? 'rgba(255,255,255,0.92)' : 'rgba(0,0,0,0.83)' }">
        <b class="font-semibold">{{ csvCount }}</b> CSV
      </span>
    </div>
  </div>

  <!-- 没配置 Step 2 时的兜底提示 -->
  <div
    v-else
    :class="embedded ? 'text-body' : 'rounded-xl px-4 py-2.5 text-body'"
    :style="embedded
      ? { color: '#f59e0b' }
      : {
          background: isDark ? 'rgba(245,158,11,0.08)' : 'rgba(245,158,11,0.06)',
          border: '1px solid rgba(245,158,11,0.25)',
          color: '#f59e0b',
        }"
  >
    本任务还未完成 Step 2 配置，无法运行。请回到「任务配置」选择场景与参数。
  </div>
</template>
