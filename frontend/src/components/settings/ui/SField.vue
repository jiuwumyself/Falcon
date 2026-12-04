<script setup lang="ts">
defineProps<{ label: string; hint?: string; error?: string; required?: boolean }>()
</script>

<template>
  <label class="block">
    <span class="flex items-baseline gap-1 text-caption font-medium text-fg-1 mb-1.5">
      {{ label }}<span v-if="required" class="text-red-500">*</span>
    </span>
    <slot />
    <span v-if="error" class="block mt-1.5 text-tiny text-red-500 dark:text-red-400">{{ error }}</span>
    <span v-else-if="hint" class="block mt-1.5 text-tiny text-fg-3 leading-relaxed">{{ hint }}</span>
  </label>
</template>
