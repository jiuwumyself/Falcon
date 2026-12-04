<script setup lang="ts">
withDefaults(defineProps<{ class?: string }>(), { class: '' })
</script>

<template>
  <div
    :class="['rounded-[28px] relative overflow-hidden', $props.class]"
    style="
      background: color-mix(in srgb, var(--raised) 86%, transparent);
      backdrop-filter: blur(24px) saturate(1.4);
      -webkit-backdrop-filter: blur(24px) saturate(1.4);
      box-shadow: var(--shell-shadow);
      border: 1px solid var(--line);
    "
  >
    <slot />
  </div>
</template>
