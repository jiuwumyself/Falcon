<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Boxes, Plus, Trash2, X, Search, LayoutDashboard, Waypoints, Coffee, ExternalLink } from 'lucide-vue-next'
import SSection from '../ui/SSection.vue'
import SButton from '../ui/SButton.vue'
import SDrawer from '../ui/SDrawer.vue'
import SField from '../ui/SField.vue'
import SInput from '../ui/SInput.vue'
import SConfirm from '../ui/SConfirm.vue'
import SEmpty from '../ui/SEmpty.vue'
import { toast, toastError } from '../ui/toast'
import { settingsApi, relTime, type ServiceRow, type GrafanaPanel } from '@/lib/settingsApi'

const rows = ref<ServiceRow[]>([])
const loading = ref(true)
const q = ref('')
async function load() {
  try { rows.value = await settingsApi.services.list() } catch (e) { toastError(e, '加载服务失败') }
  finally { loading.value = false }
}
onMounted(load)

const shown = computed(() => {
  const kw = q.value.trim().toLowerCase()
  return rows.value.filter((r) => !kw || `${r.name} ${r.description} ${r.pinpoint_app}`.toLowerCase().includes(kw))
})

const PANEL_TYPES = [
  { key: 'service', label: '服务面板', icon: LayoutDashboard },
  { key: 'trace', label: '链路面板', icon: Waypoints },
  { key: 'jvm', label: 'JVM', icon: Coffee },
] as const
const countByType = (r: ServiceRow, t: string) => r.grafana_panels.filter((p) => p.type === t).length

const open = ref(false)
const editingId = ref<number | null>(null)
const form = ref({ name: '', description: '', base_url: '', grafana_url: '', pinpoint_app: '' })
const panels = ref<GrafanaPanel[]>([])
const errors = ref<Record<string, string>>({})
const saving = ref(false)

function openNew() {
  editingId.value = null
  form.value = { name: '', description: '', base_url: '', grafana_url: '', pinpoint_app: '' }
  panels.value = []; errors.value = {}; open.value = true
}
function openEdit(r: ServiceRow) {
  editingId.value = r.id
  form.value = { name: r.name, description: r.description, base_url: r.base_url, grafana_url: r.grafana_url, pinpoint_app: r.pinpoint_app }
  panels.value = r.grafana_panels.map((p) => ({ ...p })); errors.value = {}; open.value = true
}
function addPanel(type: GrafanaPanel['type']) { panels.value.push({ name: '', url: '', type }) }

async function save() {
  errors.value = {}
  if (!form.value.name.trim()) errors.value.name = '请填写服务名'
  const ps = panels.value.filter((p) => p.url.trim() || p.name.trim())
  if (ps.some((p) => !p.url.trim())) errors.value.panels = '每个面板都需要填写 URL'
  if (Object.keys(errors.value).length) return
  saving.value = true
  const body = { ...form.value, name: form.value.name.trim(), grafana_panels: ps.map((p) => ({ ...p, url: p.url.trim(), name: p.name.trim() })) }
  try {
    if (editingId.value) await settingsApi.services.update(editingId.value, body)
    else await settingsApi.services.create(body)
    toast(editingId.value ? '服务已保存' : '服务已创建')
    open.value = false; load()
  } catch (e) { toastError(e, '保存失败') } finally { saving.value = false }
}

const removing = ref<ServiceRow | null>(null)
const busy = ref(false)
async function doRemove() {
  if (!removing.value) return
  busy.value = true
  try { await settingsApi.services.remove(removing.value.id); toast('已删除'); removing.value = null; open.value = false; load() }
  catch (e) { toastError(e, '删除失败') } finally { busy.value = false }
}
</script>

<template>
  <SSection title="被压测服务" desc="任务配置里可多选这些服务；执行页按服务嵌入 Grafana 面板、关联 Pinpoint 应用。">
    <template #actions>
      <div class="relative">
        <Search :size="14" class="absolute left-3 top-1/2 -translate-y-1/2 text-fg-4" />
        <input v-model="q" placeholder="搜索服务"
          class="h-9 w-[200px] pl-8 pr-3 rounded-lg bg-surface-1 border border-line text-caption text-fg-1 placeholder:text-fg-4 outline-none focus:border-primary" />
      </div>
      <SButton variant="primary" @click="openNew"><Plus :size="15" />新建服务</SButton>
    </template>

    <div v-if="loading" class="space-y-2">
      <div v-for="i in 4" :key="i" class="h-[64px] rounded-xl bg-surface-1 border border-line animate-pulse" />
    </div>
    <SEmpty v-else-if="!shown.length" :icon="Boxes" :title="rows.length ? '没有匹配的服务' : '还没有登记服务'" desc="登记服务后，任务里可以关联监控面板和链路追踪。">
      <SButton v-if="!rows.length" variant="primary" @click="openNew"><Plus :size="15" />新建服务</SButton>
    </SEmpty>

    <div v-else class="rounded-2xl border border-line divide-y divide-line overflow-hidden">
      <button
        v-for="r in shown" :key="r.id"
        class="w-full flex items-center gap-4 px-5 py-3.5 text-left hover:bg-surface-1 transition-colors cursor-pointer"
        @click="openEdit(r)"
      >
        <div class="w-9 h-9 rounded-xl bg-gradient-to-br from-blue-500/20 to-violet-500/20 flex items-center justify-center shrink-0">
          <span class="text-caption font-semibold text-fg-1 uppercase">{{ r.name.slice(0, 2) }}</span>
        </div>
        <div class="flex-1 min-w-0">
          <div class="flex items-center gap-2">
            <span class="text-body font-medium text-fg-1 truncate">{{ r.name }}</span>
            <span v-if="r.pinpoint_app" class="text-micro px-1.5 py-px rounded bg-teal-500/15 text-teal-600 dark:text-teal-300">Pinpoint · {{ r.pinpoint_app }}</span>
          </div>
          <p class="text-caption text-fg-3 truncate">{{ r.description || r.base_url || '—' }}</p>
        </div>
        <div class="hidden md:flex items-center gap-3 text-caption text-fg-2">
          <span v-for="t in PANEL_TYPES" :key="t.key" class="inline-flex items-center gap-1" :class="!countByType(r, t.key) && 'text-fg-4'">
            <component :is="t.icon" :size="13" />{{ countByType(r, t.key) }}
          </span>
        </div>
        <span class="w-[90px] text-right text-tiny text-fg-3 shrink-0">{{ relTime(r.updated_at) }}</span>
      </button>
    </div>

    <SDrawer :open="open" :title="editingId ? '编辑服务' : '新建服务'" :width="640" @close="open = false">
      <div class="grid grid-cols-2 gap-4">
        <SField label="服务名" required :error="errors.name" hint="任务里按这个名字引用，改名会影响已关联的任务">
          <SInput v-model="form.name" placeholder="如 exam-server" :invalid="!!errors.name" mono />
        </SField>
        <SField label="Pinpoint 应用名" hint="留空则不拉链路"><SInput v-model="form.pinpoint_app" mono /></SField>
      </div>
      <SField label="描述"><SInput v-model="form.description" placeholder="服务用途，方便别人认" /></SField>
      <div class="grid grid-cols-2 gap-4">
        <SField label="服务地址" hint="仅展示用"><SInput v-model="form.base_url" mono placeholder="https://…" /></SField>
        <SField label="Grafana 根地址" hint="没配面板时的兜底"><SInput v-model="form.grafana_url" mono placeholder="https://grafana…" /></SField>
      </div>

      <div>
        <div class="flex items-center justify-between mb-2">
          <span class="text-caption font-medium text-fg-1">Grafana 面板</span>
          <div class="flex gap-1">
            <button v-for="t in PANEL_TYPES" :key="t.key"
              class="inline-flex items-center gap-1 h-7 px-2 rounded-md text-tiny text-fg-2 hover:text-primary hover:bg-surface-2 cursor-pointer"
              @click="addPanel(t.key)"><Plus :size="12" />{{ t.label }}</button>
          </div>
        </div>
        <p v-if="!panels.length" class="text-caption text-fg-3 rounded-xl border border-dashed border-line px-4 py-6 text-center">
          还没有面板。按类型添加后，会出现在执行页对应的 tab 里。
        </p>
        <div v-else class="space-y-2">
          <div v-for="(p, i) in panels" :key="i" class="flex items-start gap-2 p-2.5 rounded-xl bg-surface-1 border border-line">
            <select v-model="p.type" class="h-8 px-2 rounded-md bg-surface-2 border border-line text-caption text-fg-1 outline-none cursor-pointer">
              <option v-for="t in PANEL_TYPES" :key="t.key" :value="t.key">{{ t.label }}</option>
            </select>
            <div class="flex-1 min-w-0 space-y-1.5">
              <input v-model="p.name" placeholder="面板名称（如 QPS / RT）" class="w-full h-8 px-2 rounded-md bg-transparent border border-line text-caption text-fg-1 placeholder:text-fg-4 outline-none focus:border-primary" />
              <div class="flex gap-1.5">
                <input v-model="p.url" placeholder="Grafana 面板分享 URL（d-solo 嵌入链接）" spellcheck="false"
                  class="flex-1 min-w-0 h-8 px-2 rounded-md bg-transparent border text-tiny font-mono text-fg-1 placeholder:text-fg-4 outline-none focus:border-primary"
                  :class="errors.panels && !p.url.trim() ? 'border-red-500/60' : 'border-line'" />
                <a v-if="p.url" :href="p.url" target="_blank" rel="noopener" class="w-8 h-8 rounded-md flex items-center justify-center text-fg-3 hover:text-primary hover:bg-surface-2" title="新窗口打开"><ExternalLink :size="13" /></a>
              </div>
            </div>
            <button class="w-8 h-8 rounded-md flex items-center justify-center text-fg-4 hover:text-red-500 hover:bg-red-500/10 cursor-pointer" @click="panels.splice(i, 1)"><X :size="14" /></button>
          </div>
        </div>
        <p v-if="errors.panels" class="mt-1.5 text-tiny text-red-500">{{ errors.panels }}</p>
      </div>

      <template #footer>
        <SButton v-if="editingId" variant="ghost" class="mr-auto !text-red-500" @click="removing = rows.find(r => r.id === editingId) ?? null"><Trash2 :size="14" />删除</SButton>
        <SButton variant="ghost" @click="open = false">取消</SButton>
        <SButton variant="primary" :loading="saving" @click="save">{{ editingId ? '保存' : '创建' }}</SButton>
      </template>
    </SDrawer>

    <SConfirm :open="!!removing" title="删除服务？" :loading="busy"
      :message="`「${removing?.name}」将被删除，已关联它的任务会失去对应的监控面板。`"
      @cancel="removing = null" @confirm="doRemove" />
  </SSection>
</template>
