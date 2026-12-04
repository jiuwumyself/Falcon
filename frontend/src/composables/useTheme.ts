import { inject, provide, readonly, ref, watchEffect, type InjectionKey, type Ref } from 'vue'

export type Theme = 'dark' | 'light'

export interface ThemeCtx {
  theme: Readonly<Ref<Theme>>
  toggleTheme: (e?: MouseEvent) => void
  ripple: Readonly<Ref<{ x: number; y: number; active: boolean }>>
}

const ThemeKey: InjectionKey<ThemeCtx> = Symbol('theme')

export function provideTheme(): ThemeCtx {
  // 默认浅色；只记住用户「主动点切换」的选择。
  // 换新 key：旧 key 'falcon-theme' 是每次加载自动写入的（值多为 dark），不代表用户意愿
  const STORE_KEY = 'falcon-theme-choice'
  const stored = typeof localStorage !== 'undefined' ? localStorage.getItem(STORE_KEY) : null
  const theme = ref<Theme>(stored === 'dark' ? 'dark' : 'light')
  const ripple = ref({ x: 0, y: 0, active: false })

  watchEffect(() => {
    document.documentElement.classList.toggle('dark', theme.value === 'dark')
  })

  const toggleTheme = (e?: MouseEvent) => {
    if (e) ripple.value = { x: e.clientX, y: e.clientY, active: true }
    setTimeout(() => {
      theme.value = theme.value === 'dark' ? 'light' : 'dark'
      try { localStorage.setItem(STORE_KEY, theme.value) } catch { /* 隐私模式 */ }
      setTimeout(() => {
        ripple.value = { ...ripple.value, active: false }
      }, 600)
    }, 50)
  }

  const ctx: ThemeCtx = {
    theme: readonly(theme),
    toggleTheme,
    ripple: readonly(ripple),
  }
  provide(ThemeKey, ctx)
  return ctx
}

export function useTheme(): ThemeCtx {
  const ctx = inject(ThemeKey)
  if (!ctx) throw new Error('useTheme() must be called inside a component under <AppLayout>')
  return ctx
}
