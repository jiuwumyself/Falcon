<script setup lang="ts">
import { Loader2 } from 'lucide-vue-next'
withDefaults(defineProps<{
  variant?: 'primary' | 'secondary' | 'ghost' | 'danger'
  size?: 'sm' | 'md'
  loading?: boolean
  disabled?: boolean
  type?: 'button' | 'submit'
}>(), { variant: 'secondary', size: 'md', type: 'button' })
</script>

<template>
  <button
    :type="type"
    :disabled="disabled || loading"
    class="inline-flex items-center justify-center gap-1.5 rounded-lg font-medium whitespace-nowrap
           transition-[background,border-color,color,box-shadow] duration-150 cursor-pointer
           disabled:opacity-45 disabled:cursor-not-allowed select-none"
    :class="[
      size === 'sm' ? 'h-8 px-3 text-caption' : 'h-9 px-4 text-body',
      variant === 'primary' && 'bg-primary text-white shadow-[0_1px_0_rgba(255,255,255,0.15)_inset,0_4px_14px_-4px_rgba(37,99,235,0.6)] hover:brightness-110',
      variant === 'secondary' && 'bg-surface-2 text-fg-1 border border-line hover:border-line-strong',
      variant === 'ghost' && 'text-fg-2 hover:text-fg-1 hover:bg-surface-2',
      variant === 'danger' && 'bg-red-500/12 text-red-500 border border-red-500/25 hover:bg-red-500/20 dark:text-red-400',
    ]"
  >
    <Loader2 v-if="loading" :size="14" class="animate-spin" />
    <slot />
  </button>
</template>
