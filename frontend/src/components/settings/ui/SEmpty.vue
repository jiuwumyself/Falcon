<script setup lang="ts">
import type { Component } from 'vue'
defineProps<{ icon: Component; title: string; desc?: string }>()
</script>

<template>
  <div class="flex flex-col items-center justify-center text-center py-16 px-6 rounded-2xl border border-dashed border-line">
    <div class="w-12 h-12 rounded-2xl bg-surface-2 flex items-center justify-center mb-4">
      <component :is="icon" :size="22" class="text-fg-3" />
    </div>
    <p class="text-body font-medium text-fg-1">{{ title }}</p>
    <p v-if="desc" class="mt-1 text-caption text-fg-3 max-w-[360px]">{{ desc }}</p>
    <div v-if="$slots.default" class="mt-5"><slot /></div>
  </div>
</template>
