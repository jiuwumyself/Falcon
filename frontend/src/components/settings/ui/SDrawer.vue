<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import { AnimatePresence, Motion } from 'motion-v'
import { X } from 'lucide-vue-next'

const props = defineProps<{ open: boolean; title: string; subtitle?: string; width?: number }>()
const emit = defineEmits<{ close: [] }>()

function onKey(e: KeyboardEvent) { if (e.key === 'Escape' && props.open) emit('close') }
onMounted(() => window.addEventListener('keydown', onKey))
onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <Teleport to="body">
    <AnimatePresence>
      <Motion
        v-if="open"
        key="backdrop"
        class="fixed inset-0 z-[90] bg-black/40 backdrop-blur-[2px]"
        :initial="{ opacity: 0 }" :animate="{ opacity: 1 }" :exit="{ opacity: 0 }"
        :transition="{ duration: 0.18 }"
        @click="emit('close')"
      />
      <Motion
        v-if="open"
        key="panel"
        as="aside"
        class="fixed top-0 right-0 bottom-0 z-[91] flex flex-col bg-background border-l border-line
               shadow-[-24px_0_60px_-20px_rgba(0,0,0,0.45)]"
        :style="{ width: `min(${width ?? 520}px, 100vw)` }"
        :initial="{ x: 40, opacity: 0 }" :animate="{ x: 0, opacity: 1 }" :exit="{ x: 40, opacity: 0 }"
        :transition="{ type: 'spring', stiffness: 420, damping: 38 }"
        role="dialog"
        aria-modal="true"
      >
        <header class="flex items-start justify-between gap-4 px-6 pt-5 pb-4 border-b border-line">
          <div class="min-w-0">
            <h2 class="text-[17px] font-semibold text-fg-1 truncate">{{ title }}</h2>
            <p v-if="subtitle" class="mt-0.5 text-caption text-fg-3">{{ subtitle }}</p>
          </div>
          <button
            class="w-8 h-8 -mr-2 rounded-lg flex items-center justify-center text-fg-3 hover:text-fg-1 hover:bg-surface-2 cursor-pointer"
            aria-label="关闭"
            @click="emit('close')"
          ><X :size="17" /></button>
        </header>
        <div class="flex-1 overflow-y-auto px-6 py-5 space-y-5">
          <slot />
        </div>
        <footer v-if="$slots.footer" class="flex items-center justify-end gap-2 px-6 py-4 border-t border-line">
          <slot name="footer" />
        </footer>
      </Motion>
    </AnimatePresence>
  </Teleport>
</template>
