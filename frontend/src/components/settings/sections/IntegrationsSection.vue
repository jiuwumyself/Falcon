<script setup lang="ts">
import { computed, onMounted, ref, type Ref } from 'vue'
import { Database, Radar, TerminalSquare, Activity, Plus, Trash2, X } from 'lucide-vue-next'
import SSection from '../ui/SSection.vue'
import SButton from '../ui/SButton.vue'
import SDrawer from '../ui/SDrawer.vue'
import SField from '../ui/SField.vue'
import SInput from '../ui/SInput.vue'
import SSwitch from '../ui/SSwitch.vue'
import SSecret from '../ui/SSecret.vue'
import SConfirm from '../ui/SConfirm.vue'
import { toast, toastError } from '../ui/toast'
import {
  settingsApi, type BackendListenerCfg, type PinpointCfg, type ArthasCfg, type PrometheusRow,
} from '@/lib/settingsApi'

// ── 单例配置：本地副本 + 脏检查 ───────────────────────────────────────
function useSingleton<T extends object>(key: 'backend-listener' | 'pinpoint' | 'arthas', secret?: keyof T) {
  const api = settingsApi.integration<T>(key)
  const saved = ref<T | null>(null) as Ref<T | null>
  // draft 非空（加载前是空对象）：模板里表单在 SField 插槽内，v-if 的空值收窄传不进插槽；
  // 是否已加载用 loaded 判断
  const draft = ref({} as T) as Ref<T>
  const loaded = ref(false)
  const saving = ref(false)
  const dirty = computed(() => {
    if (!saved.value) return false
    const a = { ...(saved.value as any) }, b = { ...(draft.value as any) }
    if (secret && b[secret] !== undefined) return true
    if (secret) { delete a[secret]; delete b[secret] }
    return JSON.stringify(a) !== JSON.stringify(b)
  })
  async function load() {
    try { saved.value = await api.get(); draft.value = JSON.parse(JSON.stringify(saved.value)); loaded.value = true } catch (e) { toastError(e, '加载配置失败') }
  }
  async function save(label: string) {
    if (!loaded.value) return
    saving.value = true
    try {
      const body = { ...(draft.value as any) }
      if (secret && body[secret] === undefined) delete body[secret]
      saved.value = await api.save(body)
      draft.value = JSON.parse(JSON.stringify(saved.value))
      toast(`${label} 已保存，立即生效`)
    } catch (e) { toastError(e, '保存失败') } finally { saving.value = false }
  }
  function reset() { if (saved.value) draft.value = JSON.parse(JSON.stringify(saved.value)) }
  return { saved, draft, loaded, saving, dirty, load, save, reset }
}

const { draft: blDraft, loaded: blLoaded, saving: blSaving, dirty: blDirty, load: blLoad, save: blSave, reset: blReset } = useSingleton<BackendListenerCfg>('backend-listener')
const { draft: ppDraft, loaded: ppLoaded, saved: ppSaved, saving: ppSaving, dirty: ppDirty, load: ppLoad, save: ppSave, reset: ppReset } = useSingleton<PinpointCfg>('pinpoint', 'auth_token')
const { draft: arDraft, loaded: arLoaded, saved: arSaved, saving: arSaving, dirty: arDirty, load: arLoad, save: arSave, reset: arReset } = useSingleton<ArthasCfg>('arthas', 'password')

// extra_args 用 key/value 行编辑
const extraRows = ref<{ k: string; v: string }[]>([])
function syncExtraFromDraft() {
  extraRows.value = Object.entries(blDraft.value.extra_args ?? {}).map(([k, v]) => ({ k, v: String(v) }))
}
function syncExtraToDraft() {
  blDraft.value.extra_args = Object.fromEntries(extraRows.value.filter((r) => r.k.trim()).map((r) => [r.k.trim(), r.v]))
}

// ── Prometheus 数据源（多条）──────────────────────────────────────────
const proms = ref<PrometheusRow[]>([])
async function loadProms() { try { proms.value = await settingsApi.prometheus.list() } catch (e) { toastError(e) } }
const pOpen = ref(false)
const pEditing = ref<PrometheusRow | null>(null)
const pForm = ref<{ name: string; url: string; enabled: boolean; auth_token?: string | null }>({ name: '', url: '', enabled: true })
const pErr = ref<Record<string, string>>({})
const pSaving = ref(false)
function openProm(r?: PrometheusRow) {
  pEditing.value = r ?? null
  pForm.value = r ? { name: r.name, url: r.url, enabled: r.enabled, auth_token: undefined } : { name: '', url: '', enabled: true, auth_token: '' }
  pErr.value = {}; pOpen.value = true
}
async function saveProm() {
  pErr.value = {}
  if (!pForm.value.name.trim()) pErr.value.name = '请填写名称'
  if (!/^https?:\/\//.test(pForm.value.url.trim())) pErr.value.url = '需以 http:// 或 https:// 开头'
  if (Object.keys(pErr.value).length) return
  pSaving.value = true
  const body: any = { ...pForm.value, name: pForm.value.name.trim(), url: pForm.value.url.trim().replace(/\/+$/, '') }
  if (body.auth_token === undefined) delete body.auth_token
  try {
    if (pEditing.value) await settingsApi.prometheus.update(pEditing.value.id, body)
    else await settingsApi.prometheus.create(body)
    toast('数据源已保存'); pOpen.value = false; loadProms()
  } catch (e) { toastError(e, '保存失败') } finally { pSaving.value = false }
}
async function toggleProm(r: PrometheusRow) {
  try { await settingsApi.prometheus.update(r.id, { enabled: !r.enabled }); r.enabled = !r.enabled }
  catch (e) { toastError(e) }
}
const pRemoving = ref<PrometheusRow | null>(null)
const pBusy = ref(false)
async function removeProm() {
  if (!pRemoving.value) return
  pBusy.value = true
  try { await settingsApi.prometheus.remove(pRemoving.value.id); toast('已删除'); pRemoving.value = null; pOpen.value = false; loadProms() }
  catch (e) { toastError(e, '删除失败') } finally { pBusy.value = false }
}

onMounted(async () => {
  await Promise.all([blLoad(), ppLoad(), arLoad(), loadProms()])
  syncExtraFromDraft()
})
</script>

<template>
  <SSection title="集成配置" desc="外部监控与诊断系统的接入参数。保存后立即生效，无需重启服务。">
    <div class="space-y-5">
      <!-- InfluxDB -->
      <section class="rounded-2xl bg-surface-1 border border-line">
        <header class="flex items-center gap-3 px-5 py-4 border-b border-line">
          <div class="w-9 h-9 rounded-xl bg-sky-500/15 flex items-center justify-center"><Database :size="17" class="text-sky-500" /></div>
          <div class="flex-1 min-w-0">
            <h3 class="text-body font-semibold text-fg-1">InfluxDB 实时指标</h3>
            <p class="text-tiny text-fg-3">压测时向所有任务注入 Backend Listener，执行页的实时曲线依赖它</p>
          </div>
          <SSwitch v-if="blLoaded" v-model="blDraft.enabled" />
        </header>
        <div v-if="blLoaded" class="p-5 space-y-4" :class="!blDraft.enabled && 'opacity-60'">
          <SField label="InfluxDB 写入地址" hint="例：http://10.0.0.1:8086/write?db=jmeter。留空时即使开启也不注入。">
            <SInput v-model="blDraft.influxdb_url" mono placeholder="http://influxdb:8086/write?db=jmeter" />
          </SField>
          <div class="grid grid-cols-2 gap-4">
            <SField label="Application 标签"><SInput v-model="blDraft.application" placeholder="可选" /></SField>
            <SField label="Measurement"><SInput v-model="blDraft.measurement" mono /></SField>
          </div>
          <SField label="实现类" hint="InfluxDB 用默认值即可；Graphite 换成 GraphiteBackendListenerClient">
            <SInput v-model="blDraft.classname" mono />
          </SField>
          <div>
            <div class="flex items-center justify-between mb-1.5">
              <span class="text-caption font-medium text-fg-1">额外参数</span>
              <button class="inline-flex items-center gap-1 text-tiny text-primary hover:underline cursor-pointer" @click="extraRows.push({ k: '', v: '' }); syncExtraToDraft()"><Plus :size="12" />添加</button>
            </div>
            <p v-if="!extraRows.length" class="text-tiny text-fg-3">无，如需可添加 percentiles、summaryOnly 等</p>
            <div v-for="(r, i) in extraRows" :key="i" class="flex gap-2 mb-1.5">
              <input v-model="r.k" placeholder="参数名" class="w-[200px] h-8 px-2 rounded-md bg-surface-1 border border-line font-mono text-caption text-fg-1 outline-none focus:border-primary" @input="syncExtraToDraft" />
              <input v-model="r.v" placeholder="值" class="flex-1 h-8 px-2 rounded-md bg-surface-1 border border-line font-mono text-caption text-fg-1 outline-none focus:border-primary" @input="syncExtraToDraft" />
              <button class="w-8 h-8 rounded-md flex items-center justify-center text-fg-4 hover:text-red-500 cursor-pointer" @click="extraRows.splice(i, 1); syncExtraToDraft()"><X :size="14" /></button>
            </div>
          </div>
        </div>
        <footer v-if="blDirty" class="flex justify-end gap-2 px-5 py-3 border-t border-line bg-primary/5 rounded-b-2xl">
          <span class="mr-auto self-center text-tiny text-primary">有未保存的修改</span>
          <SButton size="sm" variant="ghost" @click="blReset(); syncExtraFromDraft()">撤销</SButton>
          <SButton size="sm" variant="primary" :loading="blSaving" @click="blSave('InfluxDB 配置')">保存</SButton>
        </footer>
      </section>

      <div class="grid grid-cols-1 2xl:grid-cols-2 gap-5">
        <!-- Pinpoint -->
        <section class="rounded-2xl bg-surface-1 border border-line flex flex-col">
          <header class="flex items-center gap-3 px-5 py-4 border-b border-line">
            <div class="w-9 h-9 rounded-xl bg-teal-500/15 flex items-center justify-center"><Radar :size="17" class="text-teal-500" /></div>
            <div class="flex-1 min-w-0">
              <h3 class="text-body font-semibold text-fg-1">Pinpoint 链路追踪</h3>
              <p class="text-tiny text-fg-3">压测结束后自动拉取慢调用 trace</p>
            </div>
            <SSwitch v-if="ppLoaded" v-model="ppDraft.enabled" />
          </header>
          <div v-if="ppLoaded" class="p-5 space-y-4 flex-1" :class="!ppDraft.enabled && 'opacity-60'">
            <SField label="Pinpoint Web 地址"><SInput v-model="ppDraft.base_url" mono placeholder="http://pinpoint.internal:8079" /></SField>
            <div class="grid grid-cols-[1fr_120px] gap-4">
              <SField label="访问令牌" hint="内网无鉴权可留空"><SSecret v-model="ppDraft.auth_token" :is-set="ppSaved?.auth_token_set ?? false" /></SField>
              <SField label="超时（秒）"><SInput v-model="ppDraft.request_timeout_sec" type="number" /></SField>
            </div>
          </div>
          <footer v-if="ppDirty" class="flex justify-end gap-2 px-5 py-3 border-t border-line bg-primary/5 rounded-b-2xl">
            <span class="mr-auto self-center text-tiny text-primary">有未保存的修改</span>
            <SButton size="sm" variant="ghost" @click="ppReset()">撤销</SButton>
            <SButton size="sm" variant="primary" :loading="ppSaving" @click="ppSave('Pinpoint 配置')">保存</SButton>
          </footer>
        </section>

        <!-- Arthas -->
        <section class="rounded-2xl bg-surface-1 border border-line flex flex-col">
          <header class="flex items-center gap-3 px-5 py-4 border-b border-line">
            <div class="w-9 h-9 rounded-xl bg-orange-500/15 flex items-center justify-center"><TerminalSquare :size="17" class="text-orange-500" /></div>
            <div class="flex-1 min-w-0">
              <h3 class="text-body font-semibold text-fg-1">Arthas 在线诊断</h3>
              <p class="text-tiny text-fg-3">通过 zapp-server 连接 pod 终端</p>
            </div>
            <SSwitch v-if="arLoaded" v-model="arDraft.enabled" />
          </header>
          <div v-if="arLoaded" class="p-5 space-y-4 flex-1" :class="!arDraft.enabled && 'opacity-60'">
            <div class="grid grid-cols-2 gap-4">
              <SField label="HTTP 地址" hint="留空用默认"><SInput v-model="arDraft.http_base_url" mono placeholder="https://zapp-server…" /></SField>
              <SField label="WebSocket 地址" hint="留空用默认"><SInput v-model="arDraft.ws_base_url" mono placeholder="wss://zapp-server…" /></SField>
            </div>
            <div class="grid grid-cols-[1fr_1fr_100px] gap-4">
              <SField label="账号" hint="留空回落环境变量"><SInput v-model="arDraft.account" /></SField>
              <SField label="密码"><SSecret v-model="arDraft.password" :is-set="arSaved?.password_set ?? false" /></SField>
              <SField label="超时（秒）"><SInput v-model="arDraft.request_timeout_sec" type="number" /></SField>
            </div>
          </div>
          <footer v-if="arDirty" class="flex justify-end gap-2 px-5 py-3 border-t border-line bg-primary/5 rounded-b-2xl">
            <span class="mr-auto self-center text-tiny text-primary">有未保存的修改</span>
            <SButton size="sm" variant="ghost" @click="arReset()">撤销</SButton>
            <SButton size="sm" variant="primary" :loading="arSaving" @click="arSave('Arthas 配置')">保存</SButton>
          </footer>
        </section>
      </div>

      <!-- Prometheus -->
      <section class="rounded-2xl bg-surface-1 border border-line">
        <header class="flex items-center gap-3 px-5 py-4 border-b border-line">
          <div class="w-9 h-9 rounded-xl bg-rose-500/15 flex items-center justify-center"><Activity :size="17" class="text-rose-500" /></div>
          <div class="flex-1 min-w-0">
            <h3 class="text-body font-semibold text-fg-1">Prometheus 数据源</h3>
            <p class="text-tiny text-fg-3">任务配置时从这里选数据源拉服务列表，执行页按服务查资源指标</p>
          </div>
          <SButton size="sm" variant="secondary" @click="openProm()"><Plus :size="14" />添加数据源</SButton>
        </header>
        <p v-if="!proms.length" class="px-5 py-8 text-center text-caption text-fg-3">还没有数据源</p>
        <div v-else class="divide-y divide-line">
          <div v-for="r in proms" :key="r.id" class="flex items-center gap-4 px-5 py-3 hover:bg-surface-1 cursor-pointer" @click="openProm(r)">
            <div class="flex-1 min-w-0">
              <div class="flex items-center gap-2">
                <span class="text-body font-medium text-fg-1">{{ r.name }}</span>
                <span v-if="r.auth_token_set" class="text-micro px-1.5 py-px rounded bg-surface-2 text-fg-2">已配 Token</span>
              </div>
              <p class="text-tiny font-mono text-fg-3 truncate">{{ r.url }}</p>
            </div>
            <div @click.stop><SSwitch :model-value="r.enabled" @update:model-value="toggleProm(r)" /></div>
          </div>
        </div>
      </section>
    </div>

    <SDrawer :open="pOpen" :title="pEditing ? '编辑数据源' : '添加 Prometheus 数据源'" @close="pOpen = false">
      <SField label="名称" required :error="pErr.name"><SInput v-model="pForm.name" placeholder="如 ali-k8s-online" :invalid="!!pErr.name" /></SField>
      <SField label="API 根地址" required :error="pErr.url" hint="到 /api/v1 之前的部分；阿里云 ARMS 填控制台给的 Prometheus 地址">
        <SInput v-model="pForm.url" mono :invalid="!!pErr.url" placeholder="https://…/api/v1/prometheus/xxx/cn-hangzhou" />
      </SField>
      <SField label="Bearer Token" hint="内网免认证可留空">
        <SSecret v-model="pForm.auth_token" :is-set="pEditing?.auth_token_set ?? false" />
      </SField>
      <SSwitch v-model="pForm.enabled" label="启用" desc="禁用后任务配置里不再出现这个数据源" />
      <template #footer>
        <SButton v-if="pEditing" variant="ghost" class="mr-auto !text-red-500" @click="pRemoving = pEditing"><Trash2 :size="14" />删除</SButton>
        <SButton variant="ghost" @click="pOpen = false">取消</SButton>
        <SButton variant="primary" :loading="pSaving" @click="saveProm">保存</SButton>
      </template>
    </SDrawer>
    <SConfirm :open="!!pRemoving" title="删除数据源？" :loading="pBusy"
      :message="`「${pRemoving?.name}」将被删除，引用它的任务将无法查询资源指标。`"
      @cancel="pRemoving = null" @confirm="removeProm" />
  </SSection>
</template>
