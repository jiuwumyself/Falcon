<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { CalendarClock, Plus, Trash2, Repeat, Clock3, AlertCircle, Check } from 'lucide-vue-next'
import SSection from '../ui/SSection.vue'
import SButton from '../ui/SButton.vue'
import SDrawer from '../ui/SDrawer.vue'
import SField from '../ui/SField.vue'
import SInput from '../ui/SInput.vue'
import SSwitch from '../ui/SSwitch.vue'
import SConfirm from '../ui/SConfirm.vue'
import SEmpty from '../ui/SEmpty.vue'
import { toast, toastError } from '../ui/toast'
import { tasksApi } from '@/lib/api'
import { settingsApi, relTime, fmtTime, type ScheduleRow, type LoadGeneratorRow } from '@/lib/settingsApi'

const rows = ref<ScheduleRow[]>([])
const tasks = ref<{ id: number; title: string }[]>([])
const lgs = ref<LoadGeneratorRow[]>([])
const loading = ref(true)

async function load() {
  try { rows.value = await settingsApi.schedules.list() } catch (e) { toastError(e, '加载定时任务失败') }
  finally { loading.value = false }
}
onMounted(async () => {
  load()
  try {
    const [t, l] = await Promise.all([tasksApi.list(), settingsApi.loadGenerators.list()])
    // 只有完成 Step 2 配置的任务能定时跑
    tasks.value = t.results.filter((x) => (x.thread_groups_config ?? []).length).map((x) => ({ id: x.id, title: x.title }))
    lgs.value = l
  } catch (e) { toastError(e) }
})

const CRON_PRESETS = [
  { label: '每天 02:00', cron: '0 2 * * *' },
  { label: '工作日 09:00', cron: '0 9 * * 1-5' },
  { label: '每周一 03:00', cron: '0 3 * * 1' },
  { label: '每 30 分钟', cron: '*/30 * * * *' },
  { label: '每小时整点', cron: '0 * * * *' },
]
function describe(r: ScheduleRow): string {
  if (r.schedule_type === 'once') return `一次性 · ${fmtTime(r.run_at)}`
  return CRON_PRESETS.find((p) => p.cron === r.cron)?.label ?? `cron ${r.cron}`
}

// ── 编辑器 ──
const open = ref(false)
const editingId = ref<number | null>(null)
const form = ref({
  name: '', task: null as number | null, schedule_type: 'recurring' as 'once' | 'recurring',
  run_at: '', cron: '0 2 * * *', load_generators: [] as number[], enabled: true,
})
const errors = ref<Record<string, string>>({})
const saving = ref(false)
const preview = ref<{ valid: boolean; next: string[] } | null>(null)

const toLocalInput = (iso: string | null) => {
  if (!iso) return ''
  const d = new Date(iso); const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`
}
function openNew() {
  editingId.value = null
  form.value = { name: '', task: tasks.value[0]?.id ?? null, schedule_type: 'recurring', run_at: '', cron: '0 2 * * *', load_generators: [], enabled: true }
  errors.value = {}; open.value = true
}
function openEdit(r: ScheduleRow) {
  editingId.value = r.id
  form.value = { name: r.name, task: r.task, schedule_type: r.schedule_type, run_at: toLocalInput(r.run_at), cron: r.cron || '0 2 * * *', load_generators: [...r.load_generators], enabled: r.enabled }
  errors.value = {}; open.value = true
}

let previewTimer: number | undefined
watch(() => [form.value.cron, form.value.schedule_type, open.value], () => {
  clearTimeout(previewTimer)
  if (!open.value || form.value.schedule_type !== 'recurring') { preview.value = null; return }
  previewTimer = window.setTimeout(async () => {
    try { preview.value = await settingsApi.schedules.previewCron(form.value.cron) } catch { preview.value = null }
  }, 300)
})

const sortedLgs = computed(() => [...lgs.value].sort((a, b) => Number(b.status !== 'lost') - Number(a.status !== 'lost') || a.pod_name.localeCompare(b.pod_name)))
const selCapacity = computed(() => lgs.value.filter((l) => form.value.load_generators.includes(l.id)).reduce((s, l) => s + l.max_vusers, 0))
function toggleLg(id: number) {
  const s = form.value.load_generators
  const i = s.indexOf(id); i >= 0 ? s.splice(i, 1) : s.push(id)
}

async function save() {
  errors.value = {}
  if (!form.value.name.trim()) errors.value.name = '请填写名称'
  if (!form.value.task) errors.value.task = '请选择任务'
  if (form.value.schedule_type === 'once' && !form.value.run_at) errors.value.run_at = '请选择执行时间'
  if (form.value.schedule_type === 'recurring' && preview.value && !preview.value.valid) errors.value.cron = 'cron 表达式不合法'
  if (Object.keys(errors.value).length) return
  saving.value = true
  const body: any = { ...form.value, name: form.value.name.trim() }
  body.run_at = form.value.schedule_type === 'once' ? new Date(form.value.run_at).toISOString() : null
  try {
    if (editingId.value) await settingsApi.schedules.update(editingId.value, body)
    else await settingsApi.schedules.create(body)
    toast(editingId.value ? '定时任务已保存' : '定时任务已创建')
    open.value = false; load()
  } catch (e) { toastError(e, '保存失败') } finally { saving.value = false }
}
async function toggle(r: ScheduleRow) {
  try { const u = await settingsApi.schedules.update(r.id, { enabled: !r.enabled }); Object.assign(r, u); toast(u.enabled ? '已启用' : '已暂停') }
  catch (e) { toastError(e) }
}

const removing = ref<ScheduleRow | null>(null)
const busy = ref(false)
async function doRemove() {
  if (!removing.value) return
  busy.value = true
  try { await settingsApi.schedules.remove(removing.value.id); toast('已删除'); removing.value = null; open.value = false; load() }
  catch (e) { toastError(e, '删除失败') } finally { busy.value = false }
}
</script>

<template>
  <SSection title="定时任务" desc="到点自动发起压测，适合夜间回归、每日基线。只能选择已完成「任务配置」的任务。">
    <template #actions>
      <SButton variant="primary" @click="openNew"><Plus :size="15" />新建定时任务</SButton>
    </template>

    <div v-if="loading" class="space-y-2">
      <div v-for="i in 3" :key="i" class="h-[72px] rounded-xl bg-surface-1 border border-line animate-pulse" />
    </div>
    <SEmpty v-else-if="!rows.length" :icon="CalendarClock" title="还没有定时任务" desc="比如每天凌晨 2 点跑一次核心链路基线，第二天早上直接看报告。">
      <SButton variant="primary" @click="openNew"><Plus :size="15" />新建定时任务</SButton>
    </SEmpty>

    <div v-else class="space-y-2">
      <div
        v-for="r in rows" :key="r.id"
        class="flex items-center gap-4 px-5 py-4 rounded-2xl bg-surface-1 border border-line hover:border-line-strong transition-colors cursor-pointer"
        :class="!r.enabled && 'opacity-60'"
        @click="openEdit(r)"
      >
        <div class="w-10 h-10 rounded-xl flex items-center justify-center shrink-0" :class="r.schedule_type === 'recurring' ? 'bg-violet-500/15' : 'bg-sky-500/15'">
          <Repeat v-if="r.schedule_type === 'recurring'" :size="17" class="text-violet-500" />
          <Clock3 v-else :size="17" class="text-sky-500" />
        </div>
        <div class="flex-1 min-w-0">
          <div class="flex items-center gap-2">
            <span class="text-body font-medium text-fg-1 truncate">{{ r.name }}</span>
            <span class="text-tiny text-fg-3 truncate">→ {{ r.task_title }}</span>
          </div>
          <div class="mt-0.5 flex items-center gap-3 text-caption text-fg-2">
            <span>{{ describe(r) }}</span>
            <span class="text-fg-4">·</span>
            <span>{{ r.load_generators.length ? `${r.load_generators.length} 台压力机` : '主控本机' }}</span>
          </div>
        </div>
        <div class="text-right shrink-0 w-[150px]">
          <p class="text-caption text-fg-1">{{ r.enabled && r.next_run_at ? relTime(r.next_run_at) : '—' }}</p>
          <p class="text-tiny text-fg-3">{{ r.enabled && r.next_run_at ? `下次 ${fmtTime(r.next_run_at)}` : (r.enabled ? '不再触发' : '已暂停') }}</p>
        </div>
        <div class="w-[110px] shrink-0">
          <span v-if="r.last_error" class="inline-flex items-center gap-1 text-tiny text-red-500" :title="r.last_error"><AlertCircle :size="12" />上次触发失败</span>
          <span v-else-if="r.last_run_status" class="inline-flex items-center gap-1 text-tiny text-fg-2"><Check :size="12" />上次 {{ relTime(r.last_triggered_at) }}</span>
          <span v-else class="text-tiny text-fg-4">未触发过</span>
        </div>
        <div @click.stop><SSwitch :model-value="r.enabled" @update:model-value="toggle(r)" /></div>
      </div>
    </div>

    <SDrawer :open="open" :title="editingId ? '编辑定时任务' : '新建定时任务'" :width="580" @close="open = false">
      <SField label="名称" required :error="errors.name"><SInput v-model="form.name" placeholder="如 每日考试链路基线" :invalid="!!errors.name" /></SField>
      <SField label="压测任务" required :error="errors.task" hint="列表里只有已完成任务配置（Step 2）的任务">
        <select v-model="form.task" class="w-full h-9 px-3 rounded-lg bg-surface-1 border border-line text-body text-fg-1 outline-none focus:border-primary cursor-pointer">
          <option v-for="t in tasks" :key="t.id" :value="t.id">{{ t.title }}</option>
        </select>
      </SField>

      <div>
        <span class="block text-caption font-medium text-fg-1 mb-1.5">触发方式</span>
        <div class="grid grid-cols-2 gap-2">
          <button v-for="opt in [{ k: 'recurring', l: '周期执行', d: '按 cron 表达式', i: Repeat }, { k: 'once', l: '执行一次', d: '指定日期时间', i: Clock3 }]" :key="opt.k"
            class="flex items-center gap-3 p-3 rounded-xl border text-left transition-colors cursor-pointer"
            :class="form.schedule_type === opt.k ? 'border-primary bg-primary/8' : 'border-line hover:border-line-strong'"
            @click="form.schedule_type = opt.k as any">
            <component :is="opt.i" :size="16" :class="form.schedule_type === opt.k ? 'text-primary' : 'text-fg-3'" />
            <span><span class="block text-body text-fg-1">{{ opt.l }}</span><span class="block text-tiny text-fg-3">{{ opt.d }}</span></span>
          </button>
        </div>
      </div>

      <SField v-if="form.schedule_type === 'once'" label="执行时间" required :error="errors.run_at">
        <SInput v-model="form.run_at" type="datetime-local" :invalid="!!errors.run_at" />
      </SField>
      <div v-else>
        <SField label="Cron 表达式" required :error="errors.cron" hint="5 段：分 时 日 月 周，按北京时间">
          <SInput v-model="form.cron" mono :invalid="!!errors.cron || preview?.valid === false" />
        </SField>
        <div class="mt-2 flex flex-wrap gap-1.5">
          <button v-for="p in CRON_PRESETS" :key="p.cron"
            class="h-7 px-2.5 rounded-md text-tiny border transition-colors cursor-pointer"
            :class="form.cron === p.cron ? 'border-primary text-primary bg-primary/8' : 'border-line text-fg-2 hover:text-fg-1 hover:border-line-strong'"
            @click="form.cron = p.cron">{{ p.label }}</button>
        </div>
        <div v-if="preview" class="mt-3 rounded-xl border px-4 py-3" :class="preview.valid ? 'border-line bg-surface-1' : 'border-red-500/40 bg-red-500/8'">
          <p v-if="!preview.valid" class="text-caption text-red-500">表达式不合法</p>
          <template v-else>
            <p class="text-tiny text-fg-3 mb-1.5">接下来 5 次触发</p>
            <div class="grid grid-cols-1 gap-1 font-mono text-caption text-fg-1">
              <span v-for="n in preview.next" :key="n">{{ fmtTime(n) }} <span class="text-fg-3 font-sans text-tiny">（{{ relTime(n) }}）</span></span>
            </div>
          </template>
        </div>
      </div>

      <div>
        <div class="flex items-baseline justify-between mb-1.5">
          <span class="text-caption font-medium text-fg-1">压力机</span>
          <span class="text-tiny text-fg-3">{{ form.load_generators.length ? `已选 ${form.load_generators.length} 台 · 容量 ${selCapacity} VU` : '不选 = 主控本机直跑' }}</span>
        </div>
        <div class="flex flex-wrap gap-1.5 max-h-[168px] overflow-y-auto">
          <button v-for="l in sortedLgs" :key="l.id"
            class="inline-flex items-center gap-1.5 h-8 px-2.5 rounded-lg border text-caption transition-colors cursor-pointer"
            :class="form.load_generators.includes(l.id) ? 'border-primary bg-primary/10 text-fg-1' : 'border-line text-fg-2 hover:border-line-strong'"
            @click="toggleLg(l.id)">
            <span class="w-1.5 h-1.5 rounded-full" :class="l.status === 'lost' ? 'bg-fg-4' : 'bg-emerald-500'" />
            {{ l.pod_name }}<span class="text-fg-4 tabular-nums">{{ l.max_vusers }}</span>
          </button>
        </div>
      </div>

      <SSwitch v-model="form.enabled" label="启用" desc="暂停后保留配置，但不会触发" />

      <template #footer>
        <SButton v-if="editingId" variant="ghost" class="mr-auto !text-red-500" @click="removing = rows.find(r => r.id === editingId) ?? null"><Trash2 :size="14" />删除</SButton>
        <SButton variant="ghost" @click="open = false">取消</SButton>
        <SButton variant="primary" :loading="saving" @click="save">{{ editingId ? '保存' : '创建' }}</SButton>
      </template>
    </SDrawer>

    <SConfirm :open="!!removing" title="删除定时任务？" :loading="busy"
      :message="`「${removing?.name}」将不再触发，已产生的压测记录不受影响。`"
      @cancel="removing = null" @confirm="doRemove" />
  </SSection>
</template>
