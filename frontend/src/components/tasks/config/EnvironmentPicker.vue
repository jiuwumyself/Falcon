<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { Globe, ChevronDown, Settings2 } from 'lucide-vue-next'
import { api, ApiError } from '@/lib/api'
import type { Environment } from '@/types/task'

const props = defineProps<{
  modelValue: number | null
  isDark: boolean
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', v: number | null): void
}>()

const envs = ref<Environment[]>([])
const loading = ref(false)
const error = ref('')
const open = ref(false)

async function load() {
  loading.value = true
  try {
    // EnvironmentViewSet 禁了分页，直接拿数组
    envs.value = await api<Environment[]>('/environments/')
    error.value = ''
    // 如果还没选 → 优先 is_default，没人是默认就退化第一个，避免 admin 漏勾时静默不选
    if (props.modelValue == null) {
      const dflt = envs.value.find((e) => e.is_default) ?? envs.value[0]
      if (dflt) emit('update:modelValue', dflt.id)
    }
  } catch (e) {
    error.value = e instanceof ApiError ? e.humanMessage : String(e)
  } finally {
    loading.value = false
  }
}

onMounted(load)

function pick(id: number | null) {
  emit('update:modelValue', id)
  open.value = false
}

function currentLabel(): string {
  if (loading.value) return '加载中…'
  if (!envs.value.length) return '(尚无环境)'
  if (props.modelValue == null) return '未选择'
  const e = envs.value.find((x) => x.id === props.modelValue)
  return e ? e.name : '未选择'
}
</script>

<template>
  <div class="relative">
    <button
      class="flex items-center gap-2 px-3 py-1.5 rounded-lg text-body cursor-pointer"
      :style="{
        background: 'var(--fill-1)',
        border: '1px solid var(--line)',
        color: 'var(--fg-1)',
      }"
      @click="open = !open"
    >
      <Globe :size="12" :color="'var(--fg-2)'" />
      环境：{{ currentLabel() }}
      <ChevronDown :size="12" :color="'var(--fg-3)'" />
    </button>

    <!-- dropdown -->
    <div
      v-if="open"
      class="absolute top-full left-0 mt-1 w-[260px] rounded-lg z-20 py-1"
      :style="{
        background: isDark ? '#111116' : '#ffffff',
        border: '1px solid var(--line)',
        boxShadow: '0 8px 30px rgba(0,0,0,0.15)',
      }"
    >
      <p
        v-if="error"
        class="px-3 py-2 text-caption text-red-500"
      >{{ error }}</p>

      <button
        class="w-full flex items-center px-3 py-1.5 text-body cursor-pointer hover:bg-black/5"
        :style="{
          color: modelValue == null
            ? ('var(--fg-1)')
            : (isDark ? 'rgba(255,255,255,0.76)' : 'rgba(0,0,0,0.7)'),
        }"
        @click="pick(null)"
      >(不指定环境)</button>

      <button
        v-for="e in envs"
        :key="e.id"
        class="w-full flex items-center gap-1 px-3 py-1.5 text-body cursor-pointer hover:bg-black/5"
        :style="{
          color: e.id === modelValue
            ? ('var(--fg-1)')
            : (isDark ? 'rgba(255,255,255,0.86)' : 'rgba(0,0,0,0.8)'),
          background: e.id === modelValue
            ? (isDark ? 'rgba(139,92,246,0.12)' : 'rgba(139,92,246,0.08)')
            : 'transparent',
        }"
        @click="pick(e.id)"
      >
        <span class="flex-1 text-left truncate">{{ e.name }}</span>
        <span
          v-if="e.is_default"
          class="text-micro px-1.5 py-0.5 rounded"
          :style="{
            background: isDark ? 'rgba(16,185,129,0.12)' : 'rgba(16,185,129,0.1)',
            color: '#10b981',
          }"
        >默认</span>
        <span
          class="text-tiny ml-1"
          :style="{ color: 'var(--fg-3)' }"
        >{{ e.host_entries.length }} hosts</span>
      </button>

      <div
        class="border-t mt-1 pt-1.5 px-3 py-1.5 text-tiny flex items-center gap-1"
        :style="{
          borderColor: 'var(--line)',
          color: 'var(--fg-3)',
        }"
      >
        <Settings2 :size="10" />
        <a
          href="/admin/performance/environment/"
          target="_blank"
          class="underline hover:text-purple-500"
        >在 admin 里编辑环境</a>
      </div>
    </div>
  </div>
</template>
