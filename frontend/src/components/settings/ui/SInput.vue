<script setup lang="ts">
const model = defineModel<string | number | null>()
withDefaults(defineProps<{
  type?: string; placeholder?: string; mono?: boolean; invalid?: boolean; autofocus?: boolean
}>(), { type: 'text' })
</script>

<template>
  <input
    v-model="model"
    :type="type"
    :placeholder="placeholder"
    :autofocus="autofocus"
    class="w-full h-9 px-3 rounded-lg bg-surface-1 border text-body text-fg-1 placeholder:text-fg-4
           outline-none transition-[border-color,box-shadow] duration-150
           focus:border-primary focus:shadow-[0_0_0_3px_rgba(59,130,246,0.18)]"
    :class="[invalid ? 'border-red-500/60' : 'border-line hover:border-line-strong', mono && 'font-mono text-caption']"
  />
</template>
