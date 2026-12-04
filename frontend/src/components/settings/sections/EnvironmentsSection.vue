<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Globe, Plus, Trash2, Star, ClipboardPaste, X, Copy, AlertTriangle } from 'lucide-vue-next'
import SSection from '../ui/SSection.vue'
import SButton from '../ui/SButton.vue'
import SDrawer from '../ui/SDrawer.vue'
import SField from '../ui/SField.vue'
import SInput from '../ui/SInput.vue'
import SSwitch from '../ui/SSwitch.vue'
import SConfirm from '../ui/SConfirm.vue'
import SEmpty from '../ui/SEmpty.vue'
import { toast, toastError } from '../ui/toast'
import { settingsApi, relTime, type EnvironmentRow, type HostEntry } from '@/lib/settingsApi'

const rows = ref<EnvironmentRow[]>([])
const loading = ref(true)
async function load() {
  try { rows.value = await settingsApi.environments.list() } catch (e) { toastError(e, '加载环境失败') }
  finally { loading.value = false }
}
onMounted(load)

// ── 编辑器 ──
const open = ref(false)
const editingId = ref<number | null>(null)
const form = ref({ name: '', description: '', is_default: false })
const hosts = ref<HostEntry[]>([])
const errors = ref<Record<string, string>>({})
const saving = ref(false)
const pasteMode = ref(false)
const pasteText = ref('')
const hostQ = ref('')
// 保留原始下标，删除时 splice 的是真实位置
const visibleHosts = computed(() => {
  const kw = hostQ.value.trim().toLowerCase()
  const all = hosts.value.map((h, i) => ({ h, i }))
  return kw ? all.filter(({ h }) => h.hostname.toLowerCase().includes(kw) || h.ip.includes(kw)) : all
})

function openNew() {
  editingId.value = null
  form.value = { name: '', description: '', is_default: rows.value.length === 0 }
  hosts.value = [{ hostname: '', ip: '' }]
  errors.value = {}; pasteMode.value = false; open.value = true
}
function openEdit(r: EnvironmentRow) {
  editingId.value = r.id
  form.value = { name: r.name, description: r.description, is_default: r.is_default }
  hosts.value = r.host_entries.length ? r.host_entries.map((h) => ({ ...h })) : [{ hostname: '', ip: '' }]
  errors.value = {}; pasteMode.value = false; open.value = true
}
function duplicate(r: EnvironmentRow) {
  openEdit(r)
  editingId.value = null
  form.value = { name: `${r.name}-副本`, description: r.description, is_default: false }
}

const IP_RE = /^(\d{1,3})(\.\d{1,3}){3}$|^[0-9a-f:]+$/i
function hostErr(h: HostEntry): string {
  if (!h.hostname && !h.ip) return ''
  if (!h.hostname.trim()) return '缺域名'
  if (!IP_RE.test(h.ip.trim())) return 'IP 格式不对'
  return ''
}
const dupHosts = computed(() => {
  const seen = new Map<string, number>()
  hosts.value.forEach((h) => { const k = h.hostname.trim().toLowerCase(); if (k) seen.set(k, (seen.get(k) ?? 0) + 1) })
  return new Set([...seen].filter(([, n]) => n > 1).map(([k]) => k))
})

// 重复域名：JMeter DNSCacheManager 按顺序匹配、命中第一条即返回，后面的同名条目不生效
const conflictHosts = computed(() => {
  const ips = new Map<string, Set<string>>()
  hosts.value.forEach((h) => {
    const k = h.hostname.trim().toLowerCase(); if (!k) return
    if (!ips.has(k)) ips.set(k, new Set())
    ips.get(k)!.add(h.ip.trim())
  })
  return [...dupHosts.value].filter((k) => (ips.get(k)?.size ?? 0) > 1)
})
function dedupeKeepFirst() {
  const seen = new Set<string>()
  const before = hosts.value.length
  hosts.value = hosts.value.filter((h) => {
    const k = h.hostname.trim().toLowerCase()
    if (!k) return true
    if (seen.has(k)) return false
    seen.add(k); return true
  })
  toast(`已移除 ${before - hosts.value.length} 条重复映射`)
  delete errors.value.hosts
}
function dupStats(r: EnvironmentRow) {
  const m = new Map<string, Set<string>>()
  r.host_entries.forEach((h) => { const k = h.hostname.toLowerCase(); if (!m.has(k)) m.set(k, new Set()); m.get(k)!.add(h.ip) })
  const dup = r.host_entries.length - m.size
  const conflict = [...m.values()].filter((s) => s.size > 1).length
  return { dup, conflict }
}

function applyPaste() {
  const parsed: HostEntry[] = []
  for (const line of pasteText.value.split('\n')) {
    const t = line.replace(/#.*/, '').trim()
    if (!t) continue
    const [ip, ...names] = t.split(/\s+/)
    names.forEach((n) => parsed.push({ ip, hostname: n.toLowerCase() }))
  }
  if (!parsed.length) { toast('没有识别到「IP 域名」格式的行', 'error'); return }
  const existing = hosts.value.filter((h) => h.hostname || h.ip)
  const byHost = new Map(existing.map((h) => [h.hostname.toLowerCase(), h]))
  parsed.forEach((p) => byHost.set(p.hostname, p))   // 同域名以粘贴的为准
  hosts.value = [...byHost.values()]
  toast(`已导入 ${parsed.length} 条映射`)
  pasteText.value = ''; pasteMode.value = false
}

async function save() {
  errors.value = {}
  if (!form.value.name.trim()) errors.value.name = '请填写环境名称'
  const entries = hosts.value.filter((h) => h.hostname || h.ip)
  if (entries.some((h) => hostErr(h))) errors.value.hosts = '有映射格式不正确，请检查标红的行'
  else if (dupHosts.value.size) errors.value.hosts = `还有 ${dupHosts.value.size} 个重复域名，请先点上方「一键去重」或手动处理`
  if (Object.keys(errors.value).length) return
  saving.value = true
  const body = { ...form.value, name: form.value.name.trim(), host_entries: entries.map((h) => ({ hostname: h.hostname.trim(), ip: h.ip.trim() })) }
  try {
    if (editingId.value) await settingsApi.environments.update(editingId.value, body)
    else await settingsApi.environments.create(body)
    toast(editingId.value ? '环境已保存' : '环境已创建')
    open.value = false
    load()
  } catch (e) { toastError(e, '保存失败') } finally { saving.value = false }
}

async function makeDefault(r: EnvironmentRow) {
  try { await settingsApi.environments.update(r.id, { is_default: true }); toast(`「${r.name}」已设为默认`); load() }
  catch (e) { toastError(e) }
}

const removing = ref<EnvironmentRow | null>(null)
const busy = ref(false)
async function doRemove() {
  if (!removing.value) return
  busy.value = true
  try { await settingsApi.environments.remove(removing.value.id); toast('已删除'); removing.value = null; open.value = false; load() }
  catch (e) { toastError(e, '删除失败') } finally { busy.value = false }
}
</script>

<template>
  <SSection title="压测环境" desc="每个环境是一组 hosts 映射。压测时自动注入 JMeter 的 DNSCacheManager，压力机不用改 /etc/hosts。">
    <template #actions>
      <SButton variant="primary" @click="openNew"><Plus :size="15" />新建环境</SButton>
    </template>

    <div v-if="loading" class="grid grid-cols-1 lg:grid-cols-2 2xl:grid-cols-3 gap-4">
      <div v-for="i in 3" :key="i" class="h-[170px] rounded-2xl bg-surface-1 border border-line animate-pulse" />
    </div>
    <SEmpty v-else-if="!rows.length" :icon="Globe" title="还没有压测环境" desc="新建一个环境，把被压测域名映射到目标 IP。">
      <SButton variant="primary" @click="openNew"><Plus :size="15" />新建环境</SButton>
    </SEmpty>

    <div v-else class="grid grid-cols-1 lg:grid-cols-2 2xl:grid-cols-3 gap-4">
      <div
        v-for="r in rows" :key="r.id"
        class="group relative flex flex-col p-5 rounded-2xl bg-surface-1 border border-line hover:border-line-strong transition-colors cursor-pointer"
        @click="openEdit(r)"
      >
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <h3 class="text-[16px] font-semibold text-fg-1 truncate">{{ r.name }}</h3>
              <span v-if="r.is_default" class="inline-flex items-center gap-1 text-micro px-1.5 py-0.5 rounded-md bg-amber-500/15 text-amber-600 dark:text-amber-300">
                <Star :size="10" fill="currentColor" />默认
              </span>
            </div>
            <p class="mt-1 text-caption text-fg-3 line-clamp-1">{{ r.description || '无描述' }}</p>
          </div>
          <div class="flex gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity" @click.stop>
            <button class="w-7 h-7 rounded-lg flex items-center justify-center text-fg-3 hover:text-fg-1 hover:bg-surface-2 cursor-pointer" title="复制为新环境" @click="duplicate(r)"><Copy :size="13" /></button>
            <button v-if="!r.is_default" class="w-7 h-7 rounded-lg flex items-center justify-center text-fg-3 hover:text-amber-500 hover:bg-surface-2 cursor-pointer" title="设为默认" @click="makeDefault(r)"><Star :size="13" /></button>
          </div>
        </div>
        <div class="mt-4 flex-1 rounded-xl bg-surface-1 border border-line px-3 py-2 font-mono text-tiny space-y-1">
          <p v-if="!r.host_entries.length" class="text-fg-4 font-sans">暂无映射，走系统 DNS</p>
          <div v-for="h in r.host_entries.slice(0, 3)" :key="h.hostname" class="flex gap-3 truncate">
            <span class="text-fg-3 w-[112px] shrink-0">{{ h.ip }}</span><span class="text-fg-1 truncate">{{ h.hostname }}</span>
          </div>
          <p v-if="r.host_entries.length > 3" class="text-fg-3 font-sans">还有 {{ r.host_entries.length - 3 }} 条…</p>
        </div>
        <div class="mt-3 flex items-center justify-between text-tiny text-fg-3">
          <span class="flex items-center gap-2">
            {{ r.host_entries.length }} 条映射
            <span v-if="dupStats(r).dup" class="inline-flex items-center gap-1 px-1.5 py-px rounded bg-amber-500/15 text-amber-600 dark:text-amber-300"
              :title="'同一域名只有第一条生效，后面的条目被忽略'">
              <AlertTriangle :size="11" />{{ dupStats(r).dup }} 条重复<template v-if="dupStats(r).conflict">，{{ dupStats(r).conflict }} 个 IP 冲突</template>
            </span>
          </span>
          <span>更新于 {{ relTime(r.updated_at) }}</span>
        </div>
      </div>
    </div>

    <SDrawer :open="open" :title="editingId ? '编辑环境' : '新建环境'" subtitle="域名 → IP 映射只对本平台发起的压测生效" :width="600" @close="open = false">
      <div class="grid grid-cols-2 gap-4">
        <SField label="环境名称" required :error="errors.name">
          <SInput v-model="form.name" placeholder="如 生产-KGKG" :invalid="!!errors.name" />
        </SField>
        <SField label="描述"><SInput v-model="form.description" placeholder="可选" /></SField>
      </div>
      <SSwitch v-model="form.is_default" label="设为默认环境" desc="新建任务时默认选中；同一时间只有一个默认环境" />

      <div>
        <div class="flex items-center justify-between mb-2">
          <span class="text-caption font-medium text-fg-1">Hosts 映射 <span class="text-fg-3 font-normal">（{{ hosts.filter(h => h.hostname || h.ip).length }}）</span></span>
          <button class="inline-flex items-center gap-1 text-caption text-primary hover:underline cursor-pointer" @click="pasteMode = !pasteMode">
            <ClipboardPaste :size="13" />{{ pasteMode ? '逐行编辑' : '批量粘贴' }}
          </button>
        </div>

        <div v-if="dupHosts.size && !pasteMode" class="mb-3 rounded-xl border border-amber-500/35 bg-amber-500/10 px-4 py-3">
          <div class="flex items-start gap-2.5">
            <AlertTriangle :size="16" class="text-amber-500 shrink-0 mt-0.5" />
            <div class="flex-1 min-w-0 text-caption text-fg-1">
              <p>有 <b>{{ dupHosts.size }}</b> 个域名重复出现<template v-if="conflictHosts.length">，其中 <b>{{ conflictHosts.length }}</b> 个指向了不同 IP</template>。</p>
              <p class="mt-0.5 text-tiny text-fg-2">压测时同一域名只有<b>第一条</b>生效，后面的条目实际被忽略。去重会保留第一条，不改变压测行为。</p>
              <p v-if="conflictHosts.length" class="mt-1 text-tiny text-fg-3 font-mono truncate" :title="conflictHosts.join('\n')">冲突：{{ conflictHosts.slice(0, 4).join('、') }}{{ conflictHosts.length > 4 ? ' …' : '' }}</p>
            </div>
            <SButton size="sm" variant="secondary" @click="dedupeKeepFirst">一键去重</SButton>
          </div>
        </div>

        <div v-if="pasteMode" class="space-y-2">
          <textarea
            v-model="pasteText" rows="9" spellcheck="false"
            placeholder="直接粘贴 /etc/hosts 格式，一行一条：&#10;10.0.0.12  api.example.com&#10;10.0.0.13  web.example.com  www.example.com"
            class="w-full px-3 py-2.5 rounded-xl bg-surface-1 border border-line font-mono text-caption text-fg-1 placeholder:text-fg-4 outline-none focus:border-primary resize-y"
          />
          <div class="flex justify-end"><SButton size="sm" variant="primary" @click="applyPaste">导入</SButton></div>
        </div>

        <div v-else class="rounded-xl border border-line overflow-hidden">
          <div v-if="hosts.length > 20" class="px-2 py-2 border-b border-line">
            <input v-model="hostQ" placeholder="筛选域名或 IP…" class="w-full h-8 px-2.5 rounded-md bg-surface-1 border border-line text-caption text-fg-1 placeholder:text-fg-4 outline-none focus:border-primary" />
          </div>
          <div class="grid grid-cols-[1fr_168px_36px] gap-2 px-3 py-2 bg-surface-1 text-tiny text-fg-3">
            <span>域名</span><span>IP</span><span />
          </div>
          <div class="divide-y divide-line max-h-[52vh] overflow-y-auto">
            <div v-for="{ h, i } in visibleHosts" :key="i" class="grid grid-cols-[1fr_168px_36px] gap-2 px-2 py-1.5 items-center">
              <input v-model="h.hostname" placeholder="api.example.com" spellcheck="false"
                class="h-8 px-2 rounded-md bg-transparent font-mono text-caption text-fg-1 placeholder:text-fg-4 outline-none focus:bg-surface-1"
                :class="(hostErr(h) === '缺域名' || dupHosts.has(h.hostname.trim().toLowerCase())) && 'text-red-500 bg-red-500/8'" />
              <input v-model="h.ip" placeholder="10.0.0.1" spellcheck="false"
                class="h-8 px-2 rounded-md bg-transparent font-mono text-caption text-fg-1 placeholder:text-fg-4 outline-none focus:bg-surface-1"
                :class="hostErr(h) === 'IP 格式不对' && 'text-red-500 bg-red-500/8'"
                @keydown.enter="hosts.push({ hostname: '', ip: '' })" />
              <button class="w-8 h-8 rounded-md flex items-center justify-center text-fg-4 hover:text-red-500 hover:bg-red-500/10 cursor-pointer" title="删除这行" @click="hosts.splice(i, 1)"><X :size="14" /></button>
            </div>
          </div>
          <button class="w-full flex items-center justify-center gap-1.5 py-2 text-caption text-fg-2 hover:text-primary hover:bg-surface-1 border-t border-line cursor-pointer" @click="hosts.push({ hostname: '', ip: '' })">
            <Plus :size="13" />添加一行
          </button>
        </div>
        <p v-if="errors.hosts" class="mt-1.5 text-tiny text-red-500">{{ errors.hosts }}</p>
        <p v-else class="mt-1.5 text-tiny text-fg-3">只会注入脚本里实际用到的域名；IP 输入框回车可快速新增一行。</p>
      </div>

      <template #footer>
        <SButton v-if="editingId" variant="ghost" class="mr-auto !text-red-500" @click="removing = rows.find(r => r.id === editingId) ?? null"><Trash2 :size="14" />删除</SButton>
        <SButton variant="ghost" @click="open = false">取消</SButton>
        <SButton variant="primary" :loading="saving" @click="save">{{ editingId ? '保存' : '创建' }}</SButton>
      </template>
    </SDrawer>

    <SConfirm :open="!!removing" title="删除环境？" :loading="busy"
      :message="`「${removing?.name}」将被删除。仍有任务在用时会被拒绝。`"
      @cancel="removing = null" @confirm="doRemove" />
  </SSection>
</template>
