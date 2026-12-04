<script setup lang="ts">
const model = defineModel<boolean>({ default: false })
defineProps<{ label?: string; desc?: string }>()
</script>

<template>
  <button
    type="button"
    role="switch"
    :aria-checked="model"
    class="group flex items-center gap-3 text-left cursor-pointer"
    @click="model = !model"
  >
    <span
      class="relative w-9 h-5 rounded-full shrink-0 transition-colors duration-200"
      :class="model ? 'bg-primary' : 'bg-fg-4/40'"
    >
      <span
        class="absolute top-0.5 left-0.5 w-4 h-4 rounded-full bg-white shadow transition-transform duration-200"
        :class="model ? 'translate-x-4' : ''"
      />
    </span>
    <span v-if="label || desc" class="min-w-0">
      <span v-if="label" class="block text-body text-fg-1">{{ label }}</span>
      <span v-if="desc" class="block text-tiny text-fg-3">{{ desc }}</span>
    </span>
  </button>
</template>
