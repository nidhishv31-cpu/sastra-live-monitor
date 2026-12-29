import { useEffect, useState } from 'react'
import { CalendarClock, Check, Clipboard, Clock3, Code2, Laptop, Terminal } from 'lucide-react'
import {
  errorMessage, formatTime, request, type CodexSetup, type IntervalUnit, type Schedule, type ScheduleDraft,
  type Site, type WebsiteIntervalDraft,
} from './model'

type WebsiteIntervalForm = Omit<WebsiteIntervalDraft, 'interval_value'> & { interval: string }
type ScheduleForm = Omit<ScheduleDraft, 'interval_value' | 'by_website' | 'site_intervals'> & {
  mode: 'interval' | 'cron' | 'by_website'
  interval: string
  sites: WebsiteIntervalForm[]
}

const unitOptions = [
  <option key="minutes" value="minutes">Minutes</option>,
  <option key="hours" value="hours">Hours</option>,
  <option key="days" value="days">Days</option>,
]

function wholeNumber(value: string) {
  const count = Number(value)
  return Number.isSafeInteger(count) ? count : 0
}

function scheduleSettings({ mode, interval, sites, ...fields }: ScheduleForm): ScheduleDraft {
  return {
    ...fields,
    interval_value: mode === 'interval' ? wholeNumber(interval) : null,
    by_website: mode === 'by_website',
    site_intervals: mode === 'by_website'
      ? sites.map(({ interval: amount, ...site }) => ({ ...site, interval_value: wholeNumber(amount) })) : [],
  }
}

export function ScheduleSettings({ schedule, sites, interval, saved, notify }: {
  schedule: Schedule
  sites: Site[]
  interval: number
  saved: (value: Schedule) => void
  notify: (text: string, issue?: boolean) => void
}) {
  const [draft, setDraft] = useState<ScheduleForm>(() => ({
    enabled: schedule.enabled, expression: schedule.expression,
    time_zone: schedule.time_zone, background: schedule.background,
    mode: schedule.by_website ? 'by_website' : schedule.interval_value != null ? 'interval' : 'cron',
    interval: String(schedule.interval_value ?? 15),
    interval_unit: schedule.interval_unit ?? 'minutes',
    sites: sites.map(({ site }) => {
      const savedSite = schedule.site_intervals.find((item) => item.site === site)
      return {
        site, enabled: savedSite?.enabled ?? true,
        interval: String(savedSite?.interval_value ?? interval / 60),
        interval_unit: savedSite?.interval_unit ?? 'minutes',
      }
    }),
  }))
  const [preview, setPreview] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const [validating, setValidating] = useState(true)

  useEffect(() => {
    let current = true
    const timer = setTimeout(() => {
      request<string | null>('previewSchedule', scheduleSettings(draft))
        .then((value) => { if (current) { setPreview(value); setError('') } })
        .catch((failure) => { if (current) { setPreview(null); setError(errorMessage(failure)) } })
        .finally(() => { if (current) setValidating(false) })
    }, 250)
    return () => { current = false; clearTimeout(timer) }
  }, [draft])

  function edit(patch: Partial<ScheduleForm>) {
    setValidating(true)
    setDraft({ ...draft, ...patch })
  }

  function editSite(site: string, patch: Partial<WebsiteIntervalForm>) {
    edit({ sites: draft.sites.map((row) => row.site === site ? { ...row, ...patch } : row) })
  }

  async function save(event: React.FormEvent) {
    event.preventDefault()
    setSaving(true)
    try {
      const result = await request<{ schedule: Schedule; warning: string | null }>('saveSchedule', scheduleSettings(draft))
      saved(result.schedule)
      notify(result.warning ?? (result.schedule.enabled ? 'Scan schedule saved.' : 'Scan schedule paused.'), Boolean(result.warning))
    } catch (failure) {
      notify(errorMessage(failure), true)
    } finally {
      setSaving(false)
    }
  }

  const timeZone = <label>IANA time zone
    <input value={draft.time_zone} maxLength={100} placeholder="Asia/Kolkata"
      onChange={(event) => edit({ time_zone: event.target.value })} />
  </label>

  return <div className="settings-grid">
    <form className="surface settings-panel" onSubmit={save}>
      <header className="section-head"><div><h2><CalendarClock size={20} /> Recurring scans</h2>
        <p>Set when the three websites should be checked.</p></div></header>
      <fieldset className="schedule-fields" disabled={saving}>
        <label className="switch-row">
          <span><strong>Enable scheduled scans</strong><small>Use this schedule for automatic checks.</small></span>
          <input type="checkbox" role="switch" checked={draft.enabled} onChange={(event) => edit({ enabled: event.target.checked })} />
        </label>
        <div className="schedule-mode">
          <div className="view-tabs" role="group" aria-label="Schedule type">
            <button type="button" className={`view-tab ${draft.mode === 'by_website' ? 'active' : ''}`}
              aria-pressed={draft.mode === 'by_website'} onClick={() => edit({ mode: 'by_website' })}>By website</button>
            <button type="button" className={`view-tab ${draft.mode === 'interval' ? 'active' : ''}`}
              aria-pressed={draft.mode === 'interval'} onClick={() => edit({ mode: 'interval' })}>Every</button>
            <button type="button" className={`view-tab ${draft.mode === 'cron' ? 'active' : ''}`}
              aria-pressed={draft.mode === 'cron'} onClick={() => edit({ mode: 'cron' })}>Cron expression</button>
          </div>
        </div>
        {draft.mode === 'by_website' ? <>
          <div className="website-intervals">
            <div className="website-interval-head" aria-hidden="true">
              <span>Website</span><span>Every</span><span>Unit</span><span>Next run</span>
            </div>
            {draft.sites.map((site) => {
              const savedSite = schedule.by_website
                ? schedule.site_intervals.find((entry) => entry.site === site.site) : undefined
              const next = savedSite?.interval_value === wholeNumber(site.interval)
                && savedSite.interval_unit === site.interval_unit ? savedSite.next_run_at : null
              return <div className="website-interval-row" key={site.site}>
                <label className="switch-row website-interval-name">
                  <input type="checkbox" role="switch" aria-label={`Schedule for ${site.site}`}
                    checked={site.enabled} onChange={(event) => editSite(site.site, { enabled: event.target.checked })} />
                  <strong>{site.site}</strong>
                </label>
                <input aria-label={`${site.site} interval`} type="number" min={1} step={1} required value={site.interval}
                  onChange={(event) => editSite(site.site, { interval: event.target.value })} />
                <select aria-label={`${site.site} unit`} value={site.interval_unit}
                  onChange={(event) => editSite(site.site, { interval_unit: event.target.value as IntervalUnit })}>
                  {unitOptions}
                </select>
                <span className="website-interval-next">
                  {!draft.enabled || !site.enabled ? 'Paused' : next ? formatTime(next, draft.time_zone) : 'After save'}
                </span>
              </div>
            })}
          </div>
          <div className="schedule-inputs website-time-zone">{timeZone}</div>
          <p className="field-help interval-help">Each website runs on its own interval.</p>
        </> : <>
        <div className={`schedule-inputs ${draft.mode === 'interval' ? 'interval-inputs' : ''}`}>
          {draft.mode === 'interval' ? <>
            <label>Every
              <input type="number" min={1} step={1} required value={draft.interval}
                onChange={(event) => edit({ interval: event.target.value })} />
            </label>
            <label>Unit
              <select value={draft.interval_unit} onChange={(event) => edit({ interval_unit: event.target.value as IntervalUnit })}>
                {unitOptions}
              </select>
            </label>
          </> : <label>Cron expression
            <input value={draft.expression} maxLength={120} placeholder="0 9 * * 1-5"
              onChange={(event) => edit({ expression: event.target.value })} />
          </label>}
          {timeZone}
        </div>
        {draft.mode === 'interval' ? <p className="field-help interval-help">
          The first scan runs after the interval you enter.
        </p> : <>
          <p className="field-help">Minute, hour, day of month, month, day of week</p>
          <div className="presets">
          <button type="button" className="button secondary" onClick={() => edit({ expression: '0 * * * *' })}>Every hour</button>
          <button type="button" className="button secondary" onClick={() => edit({ expression: '0 9 * * 1-5' })}>Weekdays at 09:00</button>
          <button type="button" className="button secondary" onClick={() => edit({ expression: '*/15 * * * *' })}>Every 15 minutes</button>
          </div>
        </>}
        </>}
        <label className="switch-row">
          <span><strong>Run when the app is closed</strong><small>Windows must be awake and you must be signed in.</small></span>
          <input type="checkbox" role="switch" checked={draft.background} onChange={(event) => edit({ background: event.target.checked })} />
        </label>
      </fieldset>
      <footer className="settings-foot">
        <span role="status" className={error ? 'form-error' : 'muted'}>
          {validating ? 'Checking schedule…' : error || `${draft.enabled ? 'Next run' : 'Next if enabled'} ${formatTime(preview, draft.time_zone)}`}
        </span>
        <button type="submit" className="button primary" disabled={saving || validating || Boolean(error)}>
          <Check size={17} /> {saving ? 'Saving…' : 'Save schedule'}
        </button>
      </footer>
    </form>
    <aside className="surface settings-summary">
      <span className="icon-chip"><Clock3 size={21} /></span>
      <h2>Saved schedule</h2>
      <dl className="check-details">
        <div><dt>Status</dt><dd>{schedule.enabled ? 'Enabled' : 'Paused'}</dd></div>
        <div><dt>Frequency</dt><dd>{schedule.by_website ? 'By website' : schedule.interval_value != null
          ? `Every ${schedule.interval_value.toLocaleString()} ${schedule.interval_value === 1
            ? schedule.interval_unit.slice(0, -1) : schedule.interval_unit}`
          : schedule.expression}</dd></div>
        <div><dt>Next run</dt><dd>{formatTime(schedule.next_run_at, schedule.time_zone)}</dd></div>
        <div><dt>Last run</dt><dd>{formatTime(schedule.last_run_at, schedule.time_zone)}</dd></div>
        <div><dt>Time zone</dt><dd>{schedule.time_zone}</dd></div>
      </dl>
    </aside>
  </div>
}

export function CodexSettings({ notify }: { notify: (text: string, issue?: boolean) => void }) {
  const [connection, setConnection] = useState<CodexSetup | null>(null)
  const [tab, setTab] = useState<'command' | 'config'>('command')
  const [failure, setFailure] = useState('')
  useEffect(() => {
    let current = true
    request<CodexSetup>('codex').then((value) => { if (current) setConnection(value) })
      .catch((error) => { if (current) setFailure(errorMessage(error)) })
    return () => { current = false }
  }, [])

  async function copy() {
    if (!connection) return
    try {
      await request('copy', { text: connection[tab] })
      notify(tab === 'command' ? 'PowerShell command copied.' : 'TOML configuration copied.')
    } catch (error) {
      notify(errorMessage(error), true)
    }
  }

  return <div className="settings-grid">
    <section className="surface settings-panel">
      <header className="section-head"><div><h2><Terminal size={20} /> Connect to Codex</h2>
        <p>Use the local MCP server to check SASTRA websites from Codex.</p></div></header>
      <div className="codex-content">
        <div className="view-tabs" role="group" aria-label="Codex setup format">
          <button type="button" className={`view-tab ${tab === 'command' ? 'active' : ''}`} aria-pressed={tab === 'command'}
            onClick={() => setTab('command')}>PowerShell</button>
          <button type="button" className={`view-tab ${tab === 'config' ? 'active' : ''}`} aria-pressed={tab === 'config'}
            onClick={() => setTab('config')}>TOML</button>
        </div>
        <p>{tab === 'command' ? 'Paste this command into PowerShell.' : 'Add this block to your Codex config.toml file.'}</p>
        <pre><code>{connection?.[tab] ?? (failure || 'Loading configuration…')}</code></pre>
        <button type="button" className="button primary" disabled={!connection} onClick={copy}>
          <Clipboard size={17} /> {tab === 'command' ? 'Copy command' : 'Copy TOML'}
        </button>
        <p className="muted">Start a new Codex session after adding the server.</p>
      </div>
    </section>
    <aside className="surface settings-summary">
      <span className="icon-chip"><Laptop size={21} /></span>
      <h2>Available tools</h2>
      <ul className="tool-list">
        {['Check website status', 'Search saved links', 'Read the scan schedule', 'Run a scan'].map((tool) =>
          <li key={tool}><Code2 size={15} />{tool}</li>)}
      </ul>
    </aside>
  </div>
}
