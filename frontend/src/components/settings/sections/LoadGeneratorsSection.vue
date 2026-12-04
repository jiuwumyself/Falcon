<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue'
import { Server, Trash2, Pencil, Eraser, Search, Cpu, MemoryStick } from 'lucide-vue-next'
import SSection from '../ui/SSection.vue'
import SButton from '../ui/SButton.vue'
import SDrawer from '../ui/SDrawer.vue'
import SField from '../ui/SField.vue'
import SInput from '../ui/SInput.vue'
import SConfirm from '../ui/SConfirm.vue'
import SEmpty from '../ui/SEmpty.vue'
import { toast, toastError } from '../ui/toast'
import { settingsApi, relTime, fmtTime, type LoadGeneratorRow, type LgStatus } from '@/lib/settingsApi'

const rows = ref<LoadGeneratorRow[]>([])
const loading = ref(true)
const filter = ref<'all' | LgStatus>('all')
const q = ref('')

async function load(silent = false) {
  if (!silent) loading.value = true
  try { rows.value = await settingsApi.loadGenerators.list() } catch (e) { if (!silent) toastError(e, '加载压力机失败') }
  finally { loading.value = false }
}
// 心跳状态是活的：每 15s 静默刷新一次
let timer: number | undefined
onMounted(() => { load(); timer = window.setInterval(() => load(true), 15000) })
onBeforeUnmount(() => clearInterval(timer))

const STATUS: Record<LgStatus, { label: string; dot: string; text: string }> = {
  idle: { label: '空闲', dot: 'bg-emerald-500', text: 'text-emerald-600 dark:text-emerald-400' },
  busy: { label: '压测中', dot: 'bg-blue-500 animate-pulse', text: 'text-blue-600 dark:text-blue-400' },
  pending: { label: '注册中', dot: 'bg-amber-500', text: 'text-amber-600 dark:text-amber-400' },
  lost: { label: '失联', dot: 'bg-fg-4', text: 'text-fg-3' },
}
const counts = computed(() => {
  const c: Record<string, number> = { all: rows.value.length, idle: 0, busy: 0, pending: 0, lost: 0 }
  rows.value.forEach((r) => { c[r.status] = (c[r.status] ?? 0) + 1 })
  return c
})
const onlineCapacity = computed(() =>
  rows.value.filter((r) => r.status === 'idle' || r.status === 'busy').reduce((a, r) => a + r.max_vusers, 0))

const shown = computed(() => {
  const kw = q.value.trim().toLowerCase()
  return rows.value
    .filter((r) => filter.value === 'all' || r.status === filter.value)
    .filter((r) => !kw || `${r.pod_name} ${r.ip} ${r.hostname}`.toLowerCase().includes(kw))
    // 在线的排前面
    .sort((a, b) => Number(b.status !== 'lost') - Number(a.status !== 'lost') || a.pod_name.localeCompare(b.pod_name))
})

// ── 编辑 ──
const editing = ref<LoadGeneratorRow | null>(null)
const form = ref({ max_vusers: 100, ssh_user: '', ssh_port: 22, jmeter_home: '' })
const err = ref('')
const saving = ref(false)
function openEdit(r: LoadGeneratorRow) {
  editing.value = r
  form.value = { max_vusers: r.max_vusers, ssh_user: r.ssh_user, ssh_port: r.ssh_port, jmeter_home: r.jmeter_home }
  err.value = ''
}
async function save() {
  if (!editing.value) return
  const v = Number(form.value.max_vusers)
  if (!Number.isInteger(v) || v < 1 || v > 5000) { err.value = '需为 1–5000 的整数'; return }
  saving.value = true
  try {
    const body: Partial<LoadGeneratorRow> = { max_vusers: v }
    if (editing.value.transport === 'ssh') Object.assign(body, {
      ssh_user: form.value.ssh_user, ssh_port: Number(form.value.ssh_port), jmeter_home: form.value.jmeter_home,
    })
    await settingsApi.loadGenerators.update(editing.value.id, body)
    toast(`已更新 ${editing.value.pod_name}`)
    editing.value = null
    load(true)
  } catch (e) { toastError(e, '保存失败') } finally { saving.value = false }
}

// ── 删除 / 清理 ──
const removing = ref<LoadGeneratorRow | null>(null)
const purging = ref(false)
const busy = ref(false)
async function doRemove() {
  if (!removing.value) return
  busy.value = true
  try {
    await settingsApi.loadGenerators.remove(removing.value.id)
    toast(`已移除 ${removing.value.pod_name}`)
    removing.value = null
    load(true)
  } catch (e) { toastError(e, '删除失败') } finally { busy.value = false }
}
async function doPurge() {
  busy.value = true
  try {
    const r = await settingsApi.loadGenerators.purgeLost()
    toast(`已清理 ${r.deleted} 条失联记录`)
    purging.value = false
    load(true)
  } catch (e) { toastError(e, '清理失败') } finally { busy.value = false }
}

const FILTERS: { key: 'all' | LgStatus; label: string }[] = [
  { key: 'all', label: '全部' }, { key: 'idle', label: '空闲' }, { key: 'busy', label: '压测中' },
  { key: 'pending', label: '注册中' }, { key: 'lost', label: '失联' },
]
</script>

<template>
  <SSection title="压力机" desc="agent 启动后会自动注册到这里。可调整单台并发上限，失联超过一段时间的记录可以清理掉（agent 恢复后会重新注册）。">
    <template #actions>
      <SButton v-if="counts.lost" variant="secondary" size="sm" @click="purging = true">
        <Eraser :size="14" />清理失联（{{ counts.lost }}）
      </SButton>
    </template>

    <div class="flex flex-wrap items-center gap-3 mb-4">
      <div class="flex p-1 rounded-xl bg-surface-1 border border-line">
        <button
          v-for="f in FILTERS" :key="f.key"
          class="px-3 h-7 rounded-lg text-caption transition-colors cursor-pointer"
          :class="filter === f.key ? 'bg-surface-2 text-fg-1 shadow-sm font-medium' : 'text-fg-3 hover:text-fg-1'"
          @click="filter = f.key"
        >
          {{ f.label }}<span class="ml-1 tabular-nums text-fg-4">{{ counts[f.key] ?? 0 }}</span>
        </button>
      </div>
      <div class="relative">
        <Search :size="14" class="absolute left-3 top-1/2 -translate-y-1/2 text-fg-4" />
        <input
          v-model="q" placeholder="搜索 pod / IP"
          class="h-9 w-[220px] pl-8 pr-3 rounded-lg bg-surface-1 border border-line text-caption text-fg-1 placeholder:text-fg-4 outline-none focus:border-primary"
        />
      </div>
      <div class="ml-auto text-caption text-fg-2">
        在线可用并发 <b class="text-fg-1 tabular-nums">{{ onlineCapacity.toLocaleString() }}</b> VU
      </div>
    </div>

    <div v-if="loading" class="space-y-2">
      <div v-for="i in 5" :key="i" class="h-[64px] rounded-xl bg-surface-1 border border-line animate-pulse" />
    </div>
    <SEmpty v-else-if="!shown.length" :icon="Server"
      :title="rows.length ? '没有符合条件的压力机' : '还没有压力机注册'"
      desc="在 K8s 部署 falcon-agent 后，pod 起来会自动出现在这里。" />

    <div v-else class="rounded-2xl border border-line overflow-hidden">
      <table class="w-full text-left">
        <thead class="bg-surface-1 text-tiny text-fg-3 uppercase tracking-wide">
          <tr>
            <th class="px-4 py-2.5 font-medium">压力机</th>
            <th class="px-4 py-2.5 font-medium">状态</th>
            <th class="px-4 py-2.5 font-medium">资源</th>
            <th class="px-4 py-2.5 font-medium text-right">并发上限</th>
            <th class="px-4 py-2.5 font-medium">最近心跳</th>
            <th class="px-4 py-2.5 w-[88px]" />
          </tr>
        </thead>
        <tbody class="divide-y divide-line">
          <tr v-for="r in shown" :key="r.id" class="group hover:bg-surface-1 transition-colors" :class="r.status === 'lost' && 'opacity-70'">
            <td class="px-4 py-3">
              <div class="flex items-center gap-2">
                <span class="text-body font-medium text-fg-1">{{ r.pod_name }}</span>
                <span v-if="r.transport === 'ssh'" class="text-micro px-1.5 py-px rounded bg-violet-500/15 text-violet-600 dark:text-violet-300">SSH</span>
              </div>
              <div class="text-tiny text-fg-3 font-mono mt-0.5">{{ r.ip }}:{{ r.port }}</div>
            </td>
            <td class="px-4 py-3">
              <span class="inline-flex items-center gap-1.5 text-caption" :class="STATUS[r.status]?.text">
                <span class="w-2 h-2 rounded-full" :class="STATUS[r.status]?.dot" />{{ STATUS[r.status]?.label ?? r.status }}
              </span>
            </td>
            <td class="px-4 py-3 text-caption text-fg-2">
              <span class="inline-flex items-center gap-1 mr-3"><Cpu :size="13" class="text-fg-4" />{{ r.cpu_cores || '—' }} 核</span>
              <span class="inline-flex items-center gap-1"><MemoryStick :size="13" class="text-fg-4" />{{ r.memory_gb ? `${r.memory_gb.toFixed(1)} G` : '—' }}</span>
              <div class="text-tiny text-fg-4 mt-0.5">JMeter {{ r.jmeter_version || '—' }} · {{ r.orchestrator_type }}</div>
            </td>
            <td class="px-4 py-3 text-right">
              <span class="text-body font-semibold text-fg-1 tabular-nums">{{ r.max_vusers }}</span>
              <span class="text-tiny text-fg-3 ml-1">VU</span>
            </td>
            <td class="px-4 py-3 text-caption text-fg-2" :title="fmtTime(r.last_heartbeat_at)">{{ relTime(r.last_heartbeat_at) }}</td>
            <td class="px-4 py-3">
              <div class="flex justify-end gap-1 opacity-60 group-hover:opacity-100 transition-opacity">
                <button class="w-8 h-8 rounded-lg flex items-center justify-center text-fg-2 hover:text-fg-1 hover:bg-surface-2 cursor-pointer" title="编辑" @click="openEdit(r)"><Pencil :size="14" /></button>
                <button class="w-8 h-8 rounded-lg flex items-center justify-center text-fg-2 hover:text-red-500 hover:bg-red-500/10 cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed" title="移除" :disabled="r.status === 'busy'" @click="removing = r"><Trash2 :size="14" /></button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <SDrawer :open="!!editing" :title="editing?.pod_name ?? ''" :subtitle="editing ? `${editing.ip}:${editing.port} · ${editing.transport === 'ssh' ? 'SSH 直连' : 'Agent'}` : ''" @close="editing = null">
      <SField label="单台并发上限" required :error="err" hint="分片调度按这个容量切分 VU；建议按 1 核 ≈ 50–100 VU 估算。">
        <SInput v-model="form.max_vusers" type="number" :invalid="!!err" />
      </SField>
      <template v-if="editing?.transport === 'ssh'">
        <div class="grid grid-cols-2 gap-4">
          <SField label="SSH 用户"><SInput v-model="form.ssh_user" /></SField>
          <SField label="SSH 端口"><SInput v-model="form.ssh_port" type="number" /></SField>
        </div>
        <SField label="JMeter 目录" hint="机器上 JMeter 的安装路径"><SInput v-model="form.jmeter_home" mono placeholder="/usr/local/apache-jmeter-5.6.3" /></SField>
      </template>
      <div class="rounded-xl bg-surface-1 border border-line p-4 text-caption text-fg-2 space-y-1.5">
        <div class="flex justify-between"><span class="text-fg-3">注册时间</span><span>{{ fmtTime(editing?.registered_at) }}</span></div>
        <div class="flex justify-between"><span class="text-fg-3">主机名</span><span class="font-mono">{{ editing?.hostname || '—' }}</span></div>
        <div class="flex justify-between"><span class="text-fg-3">编排</span><span>{{ editing?.orchestrator_type }}</span></div>
      </div>
      <template #footer>
        <SButton variant="ghost" @click="editing = null">取消</SButton>
        <SButton variant="primary" :loading="saving" @click="save">保存</SButton>
      </template>
    </SDrawer>

    <SConfirm :open="!!removing" title="移除压力机？" :loading="busy"
      :message="`将删除 ${removing?.pod_name} 的注册记录。如果 agent 仍在运行，它会在下次心跳时重新注册。`"
      confirm-text="移除" @cancel="removing = null" @confirm="doRemove" />
    <SConfirm :open="purging" title="清理全部失联记录？" :loading="busy"
      :message="`将删除 ${counts.lost} 条失联（lost）的压力机记录，不影响在线机器。`"
      confirm-text="清理" @cancel="purging = false" @confirm="doPurge" />
  </SSection>
</template>
