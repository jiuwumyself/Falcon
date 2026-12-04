<script setup lang="ts">
import { AnimatePresence, Motion } from 'motion-v'
import { CheckCircle2, XCircle } from 'lucide-vue-next'
import { toasts } from './toast'
</script>

<template>
  <Teleport to="body">
    <div class="fixed bottom-6 left-1/2 -translate-x-1/2 z-[120] flex flex-col items-center gap-2 pointer-events-none">
      <AnimatePresence>
        <Motion
          v-for="t in toasts"
          :key="t.id"
          class="pointer-events-auto flex items-center gap-2.5 max-w-[560px] px-4 py-2.5 rounded-xl border shadow-xl backdrop-blur-xl text-body"
          :class="t.kind === 'success'
            ? 'bg-background/90 border-line text-fg-1'
            : 'bg-red-950/90 border-red-500/40 text-red-100'"
          :initial="{ opacity: 0, y: 12, scale: 0.97 }"
          :animate="{ opacity: 1, y: 0, scale: 1 }"
          :exit="{ opacity: 0, y: 8 }"
          :transition="{ type: 'spring', stiffness: 500, damping: 36 }"
        >
          <CheckCircle2 v-if="t.kind === 'success'" :size="16" class="text-emerald-500 shrink-0" />
          <XCircle v-else :size="16" class="text-red-400 shrink-0" />
          <span>{{ t.text }}</span>
        </Motion>
      </AnimatePresence>
    </div>
  </Teleport>
</template>
