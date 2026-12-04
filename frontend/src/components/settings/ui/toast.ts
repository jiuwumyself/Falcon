import { reactive } from 'vue'

export interface Toast { id: number; kind: 'success' | 'error'; text: string }
export const toasts = reactive<Toast[]>([])
let seq = 0

export function toast(text: string, kind: Toast['kind'] = 'success') {
  const id = ++seq
  toasts.push({ id, kind, text })
  setTimeout(() => {
    const i = toasts.findIndex((t) => t.id === id)
    if (i >= 0) toasts.splice(i, 1)
  }, kind === 'error' ? 6000 : 2600)
}

/** 统一把 ApiError 转成人话提示 */
export function toastError(e: unknown, prefix = '操作失败') {
  const msg = (e as { humanMessage?: string })?.humanMessage ?? (e as Error)?.message ?? String(e)
  toast(`${prefix}：${msg}`, 'error')
}
