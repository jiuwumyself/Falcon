<script setup lang="ts">
import { computed, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { AnimatePresence, Motion } from 'motion-v'
import {
  LayoutGrid, Server, Globe, Boxes, Plug, CalendarClock, ExternalLink,
} from 'lucide-vue-next'
import OverviewSection from '@/components/settings/sections/OverviewSection.vue'
import LoadGeneratorsSection from '@/components/settings/sections/LoadGeneratorsSection.vue'
import EnvironmentsSection from '@/components/settings/sections/EnvironmentsSection.vue'
import ServicesSection from '@/components/settings/sections/ServicesSection.vue'
import IntegrationsSection from '@/components/settings/sections/IntegrationsSection.vue'
import SchedulesSection from '@/components/settings/sections/SchedulesSection.vue'
import SToaster from '@/components/settings/ui/SToaster.vue'

interface NavItem { key: string; label: string; icon: Component; comp: Component }
const GROUPS: { title?: string; items: NavItem[] }[] = [
  { items: [{ key: 'overview', label: '总览', icon: LayoutGrid, comp: OverviewSection }] },
  { title: '压测资源', items: [
    { key: 'load-generators', label: '压力机', icon: Server, comp: LoadGeneratorsSection },
    { key: 'environments', label: '压测环境', icon: Globe, comp: EnvironmentsSection },
  ] },
  { title: '监控与接入', items: [
    { key: 'services', label: '被压测服务', icon: Boxes, comp: ServicesSection },
    { key: 'integrations', label: '集成配置', icon: Plug, comp: IntegrationsSection },
  ] },
  { title: '自动化', items: [
    { key: 'schedules', label: '定时任务', icon: CalendarClock, comp: SchedulesSection },
  ] },
]
const ALL = GROUPS.flatMap((g) => g.items)

// 当前分区放在 URL 里（?s=environments）：刷新不丢、可以直接发链接给同事
const route = useRoute()
const router = useRouter()
const active = computed(() => ALL.find((i) => i.key === route.query.s) ?? ALL[0])
function go(key: string) { router.replace({ query: { ...route.query, s: key } }) }
</script>

<template>
  <div class="h-full overflow-hidden pt-[68px]">
    <div class="h-full max-w-[1480px] mx-auto flex gap-6 px-6 pb-6">
      <!-- 侧栏 -->
      <aside class="w-[224px] shrink-0 flex flex-col pt-4">
        <div class="px-3 mb-5">
          <p class="text-[17px] font-semibold text-fg-1">系统设置</p>
          <p class="text-tiny text-fg-3 mt-0.5">资源、环境与外部集成</p>
        </div>
        <nav class="flex-1 overflow-y-auto space-y-5">
          <div v-for="(g, gi) in GROUPS" :key="gi">
            <p v-if="g.title" class="px-3 mb-1.5 text-micro font-medium tracking-wider text-fg-4 uppercase">{{ g.title }}</p>
            <button
              v-for="it in g.items" :key="it.key"
              class="relative w-full flex items-center gap-2.5 h-9 px-3 rounded-lg text-body transition-colors cursor-pointer"
              :class="active.key === it.key ? 'text-fg-1 font-medium' : 'text-fg-2 hover:text-fg-1 hover:bg-surface-1'"
              @click="go(it.key)"
            >
              <Motion
                v-if="active.key === it.key"
                layout-id="settings-nav-active"
                class="absolute inset-0 rounded-lg bg-surface-2 border border-line"
                :transition="{ type: 'spring', stiffness: 500, damping: 40 }"
              />
              <component :is="it.icon" :size="16" class="relative" :class="active.key === it.key ? 'text-primary' : 'text-fg-3'" />
              <span class="relative">{{ it.label }}</span>
            </button>
          </div>
        </nav>
        <a
          href="/admin/" target="_blank" rel="noopener"
          class="mt-4 flex items-center gap-2 px-3 py-2.5 rounded-lg text-caption text-fg-3 hover:text-fg-1 hover:bg-surface-1 transition-colors"
          title="Django 原生后台：查看压测记录、事件锚点等底层数据"
        >
          <ExternalLink :size="14" />原始数据后台
        </a>
      </aside>

      <!-- 内容 -->
      <main class="flex-1 min-w-0 overflow-y-auto pt-4 pr-1">
        <AnimatePresence mode="wait">
          <Motion
            :key="active.key"
            :initial="{ opacity: 0, y: 6 }" :animate="{ opacity: 1, y: 0 }" :exit="{ opacity: 0, y: -4 }"
            :transition="{ duration: 0.18 }"
            class="pb-10"
          >
            <component :is="active.comp" @go="go" />
          </Motion>
        </AnimatePresence>
      </main>
    </div>
    <SToaster />
  </div>
</template>
