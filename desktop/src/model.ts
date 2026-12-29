export type Appearance = 'Light' | 'Dark'
export type View = 'Found' | 'Added' | 'Removed' | 'Unchanged'
export const views: View[] = ['Found', 'Added', 'Removed', 'Unchanged']

export type Site = {
  site: string
  url: string
  status: string | null
  detail: string | null
  checked_at: string | null
  baseline_checked_at: string | null
  http_code: number | null
  response_ms: number | null
  link_count: number | null
}

export type Sample = {
  id: number
  site: string
  checked_at: string
  status: string
  detail: string | null
  http_code: number | null
  response_ms: number | null
  added: number
  removed: number
}

export type IntervalUnit = 'minutes' | 'hours' | 'days'
export type WebsiteIntervalDraft = {
  site: string
  enabled: boolean
  interval_value: number
  interval_unit: IntervalUnit
}
export type WebsiteInterval = WebsiteIntervalDraft & {
  next_run_at: string | null
  last_run_at: string | null
}
export type ScheduleDraft = {
  enabled: boolean
  expression: string
  time_zone: string
  background: boolean
  interval_value: number | null
  interval_unit: IntervalUnit
  by_website: boolean
  site_intervals: WebsiteIntervalDraft[]
}

export type Schedule = Omit<ScheduleDraft, 'site_intervals'> & {
  next_run_at: string | null
  last_run_at: string | null
  site_intervals: WebsiteInterval[]
}

export type MonitorState = {
  sites: Site[]
  schedule: Schedule
  appearance: Appearance
  monitoring: boolean
  interval: number
  intervalRemaining: number
  scanStarted: string | null
  scanSites: string[]
  scanErrors: Record<string, string>
  revision: number
}

export type Timeline = { from: string; until: string; samples: Sample[] }
export type LinkRow = { site: string; kind: View; checked_at: string | null; label: string; url: string }
export type Filters = {
  view: View
  site: string | null
  search: string
  days: number | null
  checked_at: string | null
}
export type LinkPage = { links: LinkRow[]; total: number; size: number }
export type CodexSetup = { command: string; config: string }

declare global {
  interface Window {
    sastra: { request<T>(method: string, args?: object): Promise<T> }
  }
}

export function request<T>(method: string, args?: object): Promise<T> {
  if (!window.sastra) return Promise.reject(new Error('Launch the dashboard in the Electron app.'))
  return window.sastra.request<T>(method, args)
}

export function errorMessage(error: unknown): string {
  return error instanceof Error
    ? error.message.replace(/^Error invoking remote method '[^']+': (Error: )?/, '')
    : String(error)
}

export function formatTime(value: string | null, zone?: string): string {
  if (!value) return '—'
  try {
    return new Intl.DateTimeFormat(undefined, {
      month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZone: zone,
    }).format(new Date(value))
  } catch {
    return value
  }
}

export function clockTime(value: number): string {
  return new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }).format(value)
}

export function countdown(seconds: number): string {
  const rounded = Math.max(0, Math.ceil(seconds))
  return `${Math.floor(rounded / 60)}:${String(rounded % 60).padStart(2, '0')}`
}

export function statusTone(status: string | null): string {
  if (status === 'Online') return 'success'
  if (status === 'Checking') return 'working'
  return !status ? 'neutral' : 'issue'
}
