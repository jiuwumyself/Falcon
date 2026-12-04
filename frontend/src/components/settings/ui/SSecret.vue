<script setup lang="ts">
// 敏感字段输入：后端从不回传明文，只告诉我们「是否已设置」。
//   model = undefined → 不修改；字符串 → 设置新值；null → 清空
import { ref, watch } from 'vue'
import { Lock } from 'lucide-vue-next'

const model = defineModel<string | null | undefined>()
const props = defineProps<{ isSet: boolean; placeholder?: string }>()
const editing = ref(!props.isSet)
watch(() => props.isSet, (v) => { editing.value = !v; model.value = undefined })

function startEdit() { editing.value = true; model.value = '' }
function clear() { model.value = null; editing.value = false }
function cancel() { model.value = undefined; editing.value = !props.isSet }
</script>

<template>
  <div v-if="!editing" class="flex items-center gap-2 h-9 px-3 rounded-lg bg-surface-1 border border-line">
    <Lock :size="13" class="text-fg-3" />
    <span class="flex-1 text-caption" :class="model === null ? 'text-amber-600 dark:text-amber-400' : 'text-fg-2'">
      {{ model === null ? '保存后将清空' : '已设置（不回显）' }}
    </span>
    <button v-if="model === null" class="text-tiny text-fg-2 hover:text-fg-1 cursor-pointer" @click="cancel">撤销</button>
    <template v-else>
      <button class="text-tiny text-primary hover:underline cursor-pointer" @click="startEdit">修改</button>
      <button class="text-tiny text-fg-3 hover:text-red-500 cursor-pointer" @click="clear">清除</button>
    </template>
  </div>
  <div v-else class="flex gap-2">
    <input
      v-model="model as string" type="password" autocomplete="new-password" :placeholder="placeholder ?? '输入新值'"
      class="flex-1 h-9 px-3 rounded-lg bg-surface-1 border border-line text-body text-fg-1 placeholder:text-fg-4 outline-none focus:border-primary focus:shadow-[0_0_0_3px_rgba(59,130,246,0.18)]"
    />
    <button v-if="isSet" class="px-2 text-tiny text-fg-3 hover:text-fg-1 cursor-pointer" @click="cancel">取消</button>
  </div>
</template>
