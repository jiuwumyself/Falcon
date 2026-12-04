<script setup lang="ts">
// 每个设置分区的页头：标题 + 一句话说明 + 右侧主操作
defineProps<{ title: string; desc?: string }>()
</script>

<template>
  <div>
    <div class="flex items-end justify-between gap-6 mb-6">
      <div class="min-w-0">
        <h1 class="text-[22px] font-semibold tracking-tight text-fg-1">{{ title }}</h1>
        <p v-if="desc" class="mt-1 text-body text-fg-3 max-w-[640px]">{{ desc }}</p>
      </div>
      <div v-if="$slots.actions" class="flex items-center gap-2 shrink-0"><slot name="actions" /></div>
    </div>
    <slot />
  </div>
</template>
