import { api } from '@/lib/api'

// 系统设置后台（/api/performance/settings/…）。敏感字段读时只给 `<f>_set`，
// 写时：省略或空串 = 不改，null = 清空。

export interface HostEntry { hostname: string; ip: string }

export interface EnvironmentRow {
  id: number
  name: string
  description: string
  is_default: boolean
  host_entries: HostEntry[]
  created_at: string
  updated_at: string
}

export interface GrafanaPanel { name: string; url: string; type: 'service' | 'trace' | 'jvm' }

export interface ServiceRow {
  id: number
  name: string
  description: string
  base_url: string
  grafana_url: string
  pinpoint_app: string
  grafana_panels: GrafanaPanel[]
  created_at: string
  updated_at: string
}

export interface PrometheusRow {
  id: number
  name: string
  url: string
  enabled: boolean
  auth_token_set: boolean
  auth_token?: string | null
  created_at: string
  updated_at: string
}

export type LgStatus = 'pending' | 'idle' | 'busy' | 'lost'

export interface LoadGeneratorRow {
  id: number
  pod_name: string
  hostname: string
  ip: string
  port: number
  base_url: string
  status: LgStatus
  cpu_cores: number
  memory_gb: number
  max_vusers: number
  jmeter_version: string
  orchestrator_type: string
  transport: 'agent' | 'ssh' | string
  ssh_user: string
  ssh_port: number
  jmeter_home: string
  registered_at: string
  last_heartbeat_at: string | null
}

export interface ScheduleRow {
  id: number
  name: string
  task: number
  task_title: string
  schedule_type: 'once' | 'recurring'
  run_at: string | null
  cron: string
  load_generators: number[]
  enabled: boolean
  next_run_at: string | null
  last_triggered_at: string | null
  last_run_id: string | null
  last_run_status: string | null
  last_error: string
}

export interface BackendListenerCfg {
  enabled: boolean
  influxdb_url: string
  classname: string
  application: string
  measurement: string
  extra_args: Record<string, string>
}
export interface PinpointCfg {
  enabled: boolean
  base_url: string
  request_timeout_sec: number
  auth_token_set: boolean
  auth_token?: string | null
}
export interface ArthasCfg {
  enabled: boolean
  http_base_url: string
  ws_base_url: string
  account: string
  request_timeout_sec: number
  password_set: boolean
  password?: string | null
}

export interface Overview {
  load_generators: { total: number; by_status: Record<LgStatus, number>; online_capacity: number }
  environments: number
  services: number
  prometheus_sources: { total: number; enabled: number }
  schedules: {
    total: number
    enabled: number
    upcoming: { id: number; name: string; task_title: string; next_run_at: string }[]
  }
  integrations: { backend_listener: boolean; pinpoint: boolean; arthas: boolean }
  recent_runs: {
    run_id: string; task_id: number; task_title: string; status: string
    virtual_users: number; created_at: string
  }[]
}

function crud<T>(base: string) {
  return {
    list: () => api<T[]>(`${base}/`),
    create: (body: Partial<T>) => api<T>(`${base}/`, { method: 'POST', body: JSON.stringify(body) }),
    update: (id: number, body: Partial<T>) =>
      api<T>(`${base}/${id}/`, { method: 'PATCH', body: JSON.stringify(body) }),
    remove: (id: number) => api<void>(`${base}/${id}/`, { method: 'DELETE' }),
  }
}

const S = '/settings'

export const settingsApi = {
  overview: () => api<Overview>(`${S}/overview/`),
  environments: crud<EnvironmentRow>(`${S}/environments`),
  services: crud<ServiceRow>(`${S}/services`),
  prometheus: crud<PrometheusRow>(`${S}/prometheus-sources`),
  loadGenerators: {
    ...crud<LoadGeneratorRow>(`${S}/load-generators`),
    purgeLost: () => api<{ deleted: number }>(`${S}/load-generators/purge-lost/`, { method: 'POST' }),
  },
  schedules: {
    ...crud<ScheduleRow>(`${S}/schedules`),
    previewCron: (cron: string) =>
      api<{ valid: boolean; next: string[] }>(`${S}/schedules/preview-cron/`, {
        method: 'POST', body: JSON.stringify({ cron }),
      }),
  },
  integration: <T>(key: 'backend-listener' | 'pinpoint' | 'arthas') => ({
    get: () => api<T>(`${S}/integrations/${key}/`),
    save: (body: Partial<T>) =>
      api<T>(`${S}/integrations/${key}/`, { method: 'PATCH', body: JSON.stringify(body) }),
  }),
}

/** 相对时间：刚刚 / 3 分钟前 / 2 小时前 / 5 天前；未来时间：3 分钟后 */
export function relTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const t = new Date(iso).getTime()
  const d = (Date.now() - t) / 1000
  const abs = Math.abs(d)
  const suffix = d >= 0 ? '前' : '后'
  if (abs < 45) return d >= 0 ? '刚刚' : '即将'
  if (abs < 3600) return `${Math.round(abs / 60)} 分钟${suffix}`
  if (abs < 86400) return `${Math.round(abs / 3600)} 小时${suffix}`
  return `${Math.round(abs / 86400)} 天${suffix}`
}

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getMonth() + 1}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
