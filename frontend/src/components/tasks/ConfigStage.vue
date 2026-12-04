<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Motion } from 'motion-v'
import {
  Save, PlayCircle, Loader, AlertCircle, CheckCircle2, Info, FileCode2, Search, Plus,
} from 'lucide-vue-next'
import { api, ApiError, tasksApi } from '@/lib/api'
import type {
  Task, ThreadGroupInfo, ThreadGroupConfig, ThreadGroupsResponse,
  ValidateResult, ValidateResponse, ExecutedTg, ScenarioId, TGKind,
} from '@/types/task'
import ScenarioTabs from './config/ScenarioTabs.vue'
import ThreadGroupPicker from './config/ThreadGroupPicker.vue'
import TgParamsForm from './config/TgParamsForm.vue'
import ThreadGroupChart from './config/ThreadGroupChart.vue'
import EnvironmentPicker from './config/EnvironmentPicker.vue'
import ServicePicker from './config/ServicePicker.vue'
import ValidateResultTable from './config/ValidateResultTable.vue'
import PreviewRunXmlModal from './config/PreviewRunXmlModal.vue'
import { scenarioById, inferScenarioFromKind, SCENARIOS } from './configStageCtx'

const props = defineProps<{
  task: Task
  isDark: boolean
}>()

const emit = defineEmits<{
  (e: 'task-updated', task: Task): void
}>()

const loading = ref(false)
const saving = ref(false)
const validating = ref(false)
const loadError = ref('')
const saveError = ref('')
const validateError = ref('')
const savedAt = ref<number>(0)

const threadGroups = ref<ThreadGroupInfo[]>([])    // 仅启用的 TG
const disabledNames = ref<string[]>([])            // 禁用的 TG 名字（仅展示提示）
const configs = ref<ThreadGroupConfig[]>([])       // 各 TG 的当前配置（同 path 对齐）
const currentPath = ref<string>('')                // 当前在编辑哪个 TG

// 每个 TG 每个场景的"上次编辑值"快照，切走前存、切回时恢复，
// 避免「场景切换 → 切回 → 参数被默认值覆盖」。session 级，不入库。
const scenarioMemo = ref<Record<string, Partial<Record<ScenarioId, { kind: TGKind; params: Record<string, any> }>>>>({})

function cloneParams(params: Record<string, any>): Record<string, any> {
  return JSON.parse(JSON.stringify(params))
}

function memoSet(path: string, scenario: ScenarioId, kind: TGKind, params: Record<string, any>) {
  if (!scenarioMemo.value[path]) scenarioMemo.value[path] = {}
  scenarioMemo.value[path][scenario] = { kind, params: cloneParams(params) }
}

function memoGet(path: string, scenario: ScenarioId) {
  return scenarioMemo.value[path]?.[scenario]
}
const environmentId = ref<number | null>(null)

// ── 缺 hosts 映射时的「一键补全」──────────────────────────────────────
// 平台查不出 IP（主控自己也解析不了这些内网域名），但能用 IP + Host 头验证候选。
// 候选来自已有环境条目，验证通过才让加，避免配错 IP 导致请求落到默认 vhost
// （踩过：HTTPS 落到 openresty 默认站点返回 404，看起来像接口路径写错）。
type HostCandidate = { ip: string; source: string; confidence: string; note: string }
type HostSuggestion = { domain: string; probe_path: string; candidates: HostCandidate[] }
const hostSuggestions = ref<HostSuggestion[]>([])
const hostProbing = ref(false)
const hostErr = ref('')
const hostAdding = ref('')

const needHostFix = computed(() =>
  validateWarnings.value.some((w) => w.includes('环境 hosts 里没有匹配')),
)

async function probeHosts() {
  if (!props.task?.id || hostProbing.value) return
  hostProbing.value = true
  hostErr.value = ''
  hostSuggestions.value = []
  try {
    const r = await tasksApi.hostSuggestions(props.task.id)
    hostSuggestions.value = r.suggestions || []
    if (!r.suggestions?.length) {
      hostErr.value = r.missing?.length
        ? '没有可用的候选 IP —— 当前环境里还没有任何 hosts 条目可供参考，请先在后台手工加一条'
        : '所有域名都已有映射，无需补全'
    }
  } catch (e) {
    hostErr.value = e instanceof ApiError ? e.humanMessage : String(e)
  } finally {
    hostProbing.value = false
  }
}

async function addHost(domain: string, ip: string) {
  if (!environmentId.value) { hostErr.value = '请先选择执行环境'; return }
  hostAdding.value = `${domain}@${ip}`
  hostErr.value = ''
  try {
    await tasksApi.addEnvHost(environmentId.value, domain, ip)
    hostSuggestions.value = hostSuggestions.value.filter((x) => x.domain !== domain)
  } catch (e) {
    hostErr.value = e instanceof ApiError ? e.humanMessage : String(e)
  } finally {
    hostAdding.value = ''
  }
}
const serviceNames = ref<string[]>([])
const prometheusSourceId = ref<number | null>(null)
const serviceSaving = ref(false)
const serviceError = ref('')
const validateResults = ref<ValidateResult[]>([])
const validateWarnings = ref<string[]>([])
const validateExecutedTgs = ref<ExecutedTg[]>([])
const validateTriggered = ref(false)
const showPreviewXml = ref(false)

// 当前 TG 的配置 (双向绑定代理)
const currentConfig = computed<ThreadGroupConfig | null>(() => {
  return configs.value.find((c) => c.path === currentPath.value) ?? null
})

const currentScenario = computed<ScenarioId>(() => {
  return currentConfig.value?.scenario ?? 'load'
})

const currentScenarioDef = computed(() => scenarioById(currentScenario.value))

// 给 ThreadGroupPicker 展示每个 TG 已选的场景
const scenarioByPath = computed<Record<string, ScenarioId>>(() => {
  const out: Record<string, ScenarioId> = {}
  for (const c of configs.value) {
    out[c.path] = c.scenario ?? inferScenarioFromKind(c.kind)
  }
  return out
})

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const r = await api<ThreadGroupsResponse>(`/tasks/${props.task.id}/thread-groups/`)
    const enabled = r.thread_groups.filter((tg) => tg.enabled)
    threadGroups.value = enabled
    disabledNames.value = r.thread_groups
      .filter((tg) => !tg.enabled)
      .map((tg) => tg.testname || `TG ${tg.path}`)

    const savedByPath = new Map<string, ThreadGroupConfig>()
    for (const c of r.saved_config) savedByPath.set(c.path, c)

    scenarioMemo.value = {}
    configs.value = enabled.map((tg) => {
      const saved = savedByPath.get(tg.path)
      if (saved) {
        // 兼容老数据：没 scenario 字段就按 kind 反推
        const scenario = saved.scenario ?? inferScenarioFromKind(saved.kind)
        const cfg: ThreadGroupConfig = { ...saved, scenario, params: cloneParams(saved.params) }
        memoSet(tg.path, scenario, cfg.kind, cfg.params)
        return cfg
      }
      // 新 TG：默认 load 场景
      const def = SCENARIOS.find((s) => s.id === 'load')!
      const cfg: ThreadGroupConfig = {
        path: tg.path,
        scenario: 'load',
        kind: def.kind,
        params: cloneParams(def.defaultParams),
      }
      memoSet(tg.path, 'load', cfg.kind, cfg.params)
      return cfg
    })

    currentPath.value = enabled[0]?.path ?? ''
    environmentId.value = r.environment ?? null
    serviceNames.value = Array.isArray(props.task.service_names) ? [...props.task.service_names] : []
    prometheusSourceId.value = props.task.prometheus_source ?? null
  } catch (e) {
    loadError.value = e instanceof ApiError ? e.humanMessage : String(e)
  } finally {
    loading.value = false
  }
}

watch(() => props.task.id, load, { immediate: true })

// —— 场景切换：先快照当前 scenario 的参数，再从 memo 恢复 next 的参数（无则取默认）—— //
function onScenarioChange(next: ScenarioId) {
  const i = configs.value.findIndex((c) => c.path === currentPath.value)
  if (i < 0) return
  const cur = configs.value[i]
  if (cur.scenario === next) return

  // 1. 把当前 scenario 的最新编辑值存进 memo
  if (cur.scenario) {
    memoSet(cur.path, cur.scenario, cur.kind, cur.params)
  }

  // 2. 从 memo 恢复 next；没有则用场景默认
  const cached = memoGet(cur.path, next)
  const def = scenarioById(next)
  const arr = configs.value.slice()
  arr[i] = {
    path: cur.path,
    scenario: next,
    kind: cached?.kind ?? def.kind,
    params: cached ? cloneParams(cached.params) : cloneParams(def.defaultParams),
  }
  configs.value = arr
}

// —— 参数微调：保留当前 TG 的 scenario / kind，并同步进 memo —— //
function onParamsChange(next: ThreadGroupConfig) {
  const i = configs.value.findIndex((c) => c.path === currentPath.value)
  if (i < 0) return
  const arr = configs.value.slice()
  arr[i] = next
  configs.value = arr
  if (next.scenario) {
    memoSet(next.path, next.scenario, next.kind, next.params)
  }
}

// service_names / prometheus_source 改变时单独 PATCH /tasks/:id/，与线程组配置解耦
async function onServiceNamesChange(next: string[]) {
  serviceNames.value = next
  serviceError.value = ''
  serviceSaving.value = true
  try {
    const updated = await tasksApi.update(props.task.id, {
      service_names: next,
      prometheus_source: prometheusSourceId.value,
    })
    emit('task-updated', updated)
  } catch (e) {
    serviceError.value = e instanceof ApiError ? e.humanMessage : String(e)
  } finally {
    serviceSaving.value = false
  }
}

async function onPrometheusSourceChange(sourceId: number | null) {
  prometheusSourceId.value = sourceId
  // 如果已有选中的服务，立即保存数据源变更
  if (serviceNames.value.length || sourceId) {
    serviceSaving.value = true
    serviceError.value = ''
    try {
      const updated = await tasksApi.update(props.task.id, {
        prometheus_source: sourceId,
        service_names: serviceNames.value,
      })
      emit('task-updated', updated)
    } catch (e) {
      serviceError.value = e instanceof ApiError ? e.humanMessage : String(e)
    } finally {
      serviceSaving.value = false
    }
  }
}

async function save() {
  if (saving.value) return
  saving.value = true
  saveError.value = ''
  try {
    const updated = await api<Task>(`/tasks/${props.task.id}/thread-groups/`, {
      method: 'PATCH',
      body: JSON.stringify({
        thread_groups: configs.value,
        environment_id: environmentId.value,
      }),
    })
    emit('task-updated', updated)
    savedAt.value = Date.now()
  } catch (e) {
    saveError.value = e instanceof ApiError ? e.humanMessage : String(e)
  } finally {
    saving.value = false
  }
}

async function validate() {
  if (validating.value) return
  validating.value = true
  validateError.value = ''
  validateTriggered.value = true
  try {
    const r = await api<ValidateResponse>(
      `/tasks/${props.task.id}/validate/`,
      {
        method: 'POST',
        body: JSON.stringify({ environment_id: environmentId.value }),
      },
    )
    validateResults.value = r.results
    validateWarnings.value = r.warnings || []
    validateExecutedTgs.value = r.executed_tgs || []
  } catch (e) {
    validateError.value = e instanceof ApiError ? e.humanMessage : String(e)
  } finally {
    validating.value = false
  }
}

const showSaved = computed(() => savedAt.value > 0 && Date.now() - savedAt.value < 4000)
</script>

<template>
  <div class="h-full flex flex-col gap-3 min-h-0">
    <!-- Loading / empty -->
    <div
      v-if="loading"
      class="flex items-center gap-2 text-body py-4"
      :style="{ color: isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.66)' }"
    >
      <Motion
        as="div"
        :animate="{ rotate: 360 }"
        :transition="{ duration: 1, repeat: Infinity, ease: 'linear' }"
        class="flex"
      >
        <Loader :size="14" />
      </Motion>
      加载配置…
    </div>

    <p v-if="loadError" class="text-body text-red-500 flex items-center gap-1">
      <AlertCircle :size="12" /> {{ loadError }}
    </p>

    <template v-if="!loading && !loadError">
      <!-- ① TG Picker (多 TG 才显示) -->
      <ThreadGroupPicker
        :thread-groups="threadGroups"
        :scenario-by-path="scenarioByPath"
        :current-path="currentPath"
        :is-dark="isDark"
        @update:current-path="currentPath = $event"
      />

      <!-- 禁用 TG 的提示 (如果有) -->
      <div
        v-if="disabledNames.length"
        class="flex items-start gap-2 px-3 py-1.5 rounded-md text-caption flex-shrink-0"
        :style="{
          background: isDark ? 'rgba(255,255,255,0.03)' : 'rgba(0,0,0,0.025)',
          color: isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.66)',
        }"
      >
        <Info :size="11" class="flex-shrink-0 mt-0.5" />
        <span>
          Step 1 禁用了 {{ disabledNames.length }} 个线程组（{{ disabledNames.join('、') }}），
          保存时保留原样不参与配置；执行压测时 JMeter 会跳过。
        </span>
      </div>

      <!-- ② Scenario Tabs + description -->
      <div v-if="currentConfig" class="flex-shrink-0">
        <ScenarioTabs
          :model-value="currentScenario"
          :is-dark="isDark"
          @update:model-value="onScenarioChange"
        />
      </div>

      <!-- 覆盖提示：Step 2 存了配置后，脚本里线程组自身的并发/时长参数一律不生效。
           不写清楚的话，用户会以为「脚本里写了 90 秒怎么跑了 390 秒」是 bug。 -->
      <p
        v-if="currentConfig"
        class="flex-shrink-0 text-caption leading-relaxed m-0"
        :style="{ color: isDark ? 'rgba(255,255,255,0.66)' : 'rgba(0,0,0,0.62)' }"
      >
        以下配置会覆盖脚本里该线程组自身的并发数与时长；「稳态时长」不含 Ramp-up，实际运行 = Ramp-up + 稳态时长。
      </p>

      <!-- ③ Left form / Right chart -->
      <div
        v-if="currentConfig"
        class="flex-1 min-h-0 grid gap-4"
        :style="{ gridTemplateColumns: '35fr 65fr' }"
      >
        <!-- Left column: params + env + actions -->
        <div class="flex flex-col gap-4 min-h-0 overflow-y-auto pr-1">
          <TgParamsForm
            :config="currentConfig"
            :is-dark="isDark"
            @update:config="onParamsChange"
          />

          <div class="flex flex-col gap-2">
            <p
              class="text-tiny uppercase tracking-[0.2em]"
              :style="{ color: isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.66)' }"
            >执行环境</p>
            <EnvironmentPicker v-model="environmentId" :is-dark="isDark" />
          </div>

          <div class="flex flex-col gap-2">
            <p
              class="text-tiny uppercase tracking-[0.2em] flex items-center gap-1.5"
              :style="{ color: isDark ? 'rgba(255,255,255,0.72)' : 'rgba(0,0,0,0.66)' }"
            >
              被压测服务
              <Loader v-if="serviceSaving" :size="10" class="animate-spin" />
            </p>
            <ServicePicker
              :model-value="serviceNames"
              :source-id="prometheusSourceId"
              :is-dark="isDark"
              @update:model-value="onServiceNamesChange"
              @update:source-id="onPrometheusSourceChange"
            />
            <p v-if="serviceError" class="text-caption text-red-500 flex items-center gap-1">
              <AlertCircle :size="11" /> {{ serviceError }}
            </p>
          </div>

          <div class="flex flex-col gap-2 mt-auto pt-3">
            <div v-if="saveError" class="text-caption text-red-500 flex items-center gap-1">
              <AlertCircle :size="11" /> {{ saveError }}
            </div>
            <div v-if="showSaved" class="text-caption flex items-center gap-1" style="color: #10b981">
              <CheckCircle2 :size="11" /> 已保存 · 跑压测时按当前配置生成
            </div>
            <button
              class="self-start flex items-center gap-1 text-caption cursor-pointer hover:underline"
              :style="{ color: isDark ? 'rgba(167,139,250,0.85)' : '#7c3aed' }"
              @click="showPreviewXml = true"
            >
              <FileCode2 :size="11" />
              预览跑压测用 XML
            </button>
            <div class="flex gap-2">
              <button
                class="flex-1 px-3 py-2 rounded-lg text-body flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50"
                :disabled="validating || !configs.length"
                :style="{
                  background: isDark ? 'rgba(59,130,246,0.12)' : 'rgba(59,130,246,0.08)',
                  color: '#3b82f6',
                  border: `1px solid ${isDark ? 'rgba(59,130,246,0.25)' : 'rgba(59,130,246,0.22)'}`,
                }"
                @click="validate"
              >
                <Motion
                  v-if="validating"
                  as="div"
                  :animate="{ rotate: 360 }"
                  :transition="{ duration: 1, repeat: Infinity, ease: 'linear' }"
                  class="flex"
                >
                  <Loader :size="12" />
                </Motion>
                <PlayCircle v-else :size="12" />
                {{ validating ? '试跑中…' : '试跑' }}
              </button>
              <button
                class="flex-1 px-3 py-2 rounded-lg text-body text-white flex items-center justify-center gap-1.5 cursor-pointer disabled:opacity-50"
                :disabled="saving || !configs.length"
                :style="{
                  background: `linear-gradient(135deg, ${currentScenarioDef.color}, ${currentScenarioDef.color}aa)`,
                  boxShadow: `0 4px 14px ${currentScenarioDef.color}44`,
                }"
                @click="save"
              >
                <Motion
                  v-if="saving"
                  as="div"
                  :animate="{ rotate: 360 }"
                  :transition="{ duration: 1, repeat: Infinity, ease: 'linear' }"
                  class="flex"
                >
                  <Loader :size="12" />
                </Motion>
                <Save v-else :size="12" />
                {{ saving ? '保存中…' : '保存配置' }}
              </button>
            </div>
          </div>
        </div>

        <!-- Right column: chart + results -->
        <div class="flex flex-col gap-3 min-h-0">
          <ThreadGroupChart
            :kind="currentConfig.kind"
            :params="currentConfig.params"
            :scenario-color="currentScenarioDef.color"
            :is-dark="isDark"
          />

          <!-- Validate results -->
          <div v-if="validateError" class="text-caption text-red-500 flex items-center gap-1">
            <AlertCircle :size="11" /> {{ validateError }}
          </div>
          <!-- 缺 hosts 映射：一键补全（候选来自已有环境条目，加之前用 Host 头验证过） -->
          <div v-if="needHostFix" class="flex-shrink-0 flex flex-col gap-2">
            <button
              class="self-start px-2.5 py-1.5 rounded-md text-caption flex items-center gap-1.5 cursor-pointer disabled:opacity-50"
              :style="{
                background: isDark ? 'rgba(245,158,11,0.12)' : 'rgba(245,158,11,0.1)',
                color: '#f59e0b',
                border: `1px solid ${isDark ? 'rgba(245,158,11,0.3)' : 'rgba(245,158,11,0.25)'}`,
              }"
              :disabled="hostProbing"
              @click="probeHosts"
            >
              <Loader v-if="hostProbing" :size="11" class="animate-spin" />
              <Search v-else :size="11" />
              {{ hostProbing ? '正在探测候选 IP…' : '查找可用 IP 并补全 hosts' }}
            </button>

            <p v-if="hostErr" class="text-caption" :style="{ color: '#ef4444' }">{{ hostErr }}</p>

            <div
              v-for="sug in hostSuggestions"
              :key="sug.domain"
              class="rounded-md p-2.5 flex flex-col gap-1.5"
              :style="{
                background: isDark ? 'rgba(255,255,255,0.02)' : 'rgba(0,0,0,0.02)',
                border: `1px solid ${isDark ? 'rgba(255,255,255,0.08)' : 'rgba(0,0,0,0.08)'}`,
              }"
            >
              <div class="text-caption font-mono" :style="{ color: isDark ? '#fff' : '#1a1a2e' }">
                {{ sug.domain }}
                <span class="ml-1.5 opacity-50">探测 {{ sug.probe_path }}</span>
              </div>
              <div
                v-for="c in sug.candidates"
                :key="c.ip"
                class="flex items-center gap-2 text-caption"
              >
                <span
                  class="px-1.5 py-0.5 rounded text-tiny flex-shrink-0"
                  :style="{
                    background: c.confidence === 'good' ? 'rgba(16,185,129,0.14)'
                      : c.confidence === 'doubtful' ? 'rgba(245,158,11,0.14)' : 'rgba(239,68,68,0.12)',
                    color: c.confidence === 'good' ? '#10b981'
                      : c.confidence === 'doubtful' ? '#f59e0b' : '#ef4444',
                  }"
                >{{ c.confidence === 'good' ? '可用' : c.confidence === 'doubtful' ? '存疑' : '不通' }}</span>
                <span class="font-mono flex-shrink-0" :style="{ color: isDark ? '#fff' : '#1a1a2e' }">{{ c.ip }}</span>
                <span class="flex-1 truncate opacity-60">{{ c.note }} · {{ c.source }}</span>
                <button
                  v-if="c.confidence !== 'unreachable'"
                  class="px-2 py-0.5 rounded text-tiny flex items-center gap-1 cursor-pointer flex-shrink-0 disabled:opacity-50"
                  :style="{
                    background: 'rgba(59,130,246,0.12)', color: '#3b82f6',
                    border: '1px solid rgba(59,130,246,0.25)',
                  }"
                  :disabled="hostAdding === `${sug.domain}@${c.ip}`"
                  @click="addHost(sug.domain, c.ip)"
                >
                  <Plus :size="9" /> 加入环境
                </button>
              </div>
            </div>
          </div>

          <div v-if="validateTriggered && !validateError" class="flex-1 min-h-0 overflow-y-auto">
            <ValidateResultTable
              :results="validateResults"
              :warnings="validateWarnings"
              :executed-tgs="validateExecutedTgs"
              :is-dark="isDark"
            />
          </div>
        </div>
      </div>

      <p
        v-else-if="!loading"
        class="text-body py-4 text-center"
        :style="{ color: isDark ? 'rgba(255,255,255,0.64)' : 'rgba(0,0,0,0.58)' }"
      >该 JMX 里没有启用的线程组</p>
    </template>

    <PreviewRunXmlModal
      :visible="showPreviewXml"
      :task-id="props.task.id"
      :is-dark="isDark"
      @close="showPreviewXml = false"
    />
  </div>
</template>
