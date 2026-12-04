<script setup lang="ts">
import { AnimatePresence, Motion } from 'motion-v'
import { AlertTriangle } from 'lucide-vue-next'
import SButton from './SButton.vue'

defineProps<{ open: boolean; title: string; message?: string; confirmText?: string; loading?: boolean }>()
const emit = defineEmits<{ confirm: []; cancel: [] }>()
</script>

<template>
  <Teleport to="body">
    <AnimatePresence>
      <Motion
        v-if="open"
        class="fixed inset-0 z-[100] flex items-center justify-center bg-black/45 backdrop-blur-[2px] p-4"
        :initial="{ opacity: 0 }" :animate="{ opacity: 1 }" :exit="{ opacity: 0 }"
        :transition="{ duration: 0.15 }"
        @click.self="emit('cancel')"
      >
        <Motion
          class="w-full max-w-[400px] rounded-2xl bg-background border border-line p-6 shadow-2xl"
          :initial="{ scale: 0.96, y: 8 }" :animate="{ scale: 1, y: 0 }"
          :transition="{ type: 'spring', stiffness: 500, damping: 34 }"
        >
          <div class="flex gap-3.5">
            <div class="w-10 h-10 shrink-0 rounded-full bg-red-500/12 flex items-center justify-center">
              <AlertTriangle :size="19" class="text-red-500" />
            </div>
            <div class="min-w-0">
              <h3 class="text-[16px] font-semibold text-fg-1">{{ title }}</h3>
              <p v-if="message" class="mt-1.5 text-body text-fg-2 leading-relaxed">{{ message }}</p>
            </div>
          </div>
          <div class="mt-6 flex justify-end gap-2">
            <SButton variant="ghost" @click="emit('cancel')">取消</SButton>
            <SButton variant="danger" :loading="loading" @click="emit('confirm')">{{ confirmText ?? '删除' }}</SButton>
          </div>
        </Motion>
      </Motion>
    </AnimatePresence>
  </Teleport>
</template>
