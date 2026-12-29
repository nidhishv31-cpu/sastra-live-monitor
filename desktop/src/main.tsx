import { useCallback, useEffect, useLayoutEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {
  Activity, CalendarClock, CircleAlert, CircleCheck, ListFilter, Moon, Play, Radio, Square, Sun, Terminal, X,
} from 'lucide-react'
import { History } from './history'
import { Overview } from './overview'
import { CodexSettings, ScheduleSettings } from './settings'
import {
  countdown, errorMessage, formatTime, request, type Filters, type MonitorState, type Timeline, type View,
} from './model'
import './style.css'

const sections = [
  { id: 'overview', label: 'Overview', title: 'Website monitor', description: 'Live status and link changes across the three SASTRA websites.', icon: Activity },
  { id: 'history', label: 'Link history', title: 'Website links', description: 'Find what appeared, disappeared, or stayed the same.', icon: ListFilter },
  { id: 'schedule', label: 'Schedule', title: 'Scan schedule', description: 'Choose when a scan runs and whether it can run in the background.', icon: CalendarClock },
  { id: 'codex', label: 'Codex MCP', title: 'Codex MCP', description: 'Give Codex access to the monitor’s local tools.', icon: Terminal },
] as const
type Section = typeof sections[number]['id']
const initialFilters: Filters = { view: 'Found', site: 'Homepage', search: '', days: null, checked_at: null }

function App() {
  const [page, setPage] = useState<Section>('overview')
  const [state, setState] = useState<MonitorState | null>(null)
  const [timeline, setTimeline] = useState<Timeline | null>(null)
  const [filters, setFilters] = useState<Filters>(initialFilters)
  const [selectedSite, setSelectedSite] = useState('Homepage')
  const [notice, setNotice] = useState<{ text: string; issue: boolean } | null>(null)
  const [failure, setFailure] = useState('')
  const [working, setWorking] = useState(false)
  const theme = state?.appearance ?? 'Light'
  const section = sections.find((item) => item.id === page) ?? sections[0]

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme.toLowerCase()
  }, [theme])

  const refresh = useCallback(async () => {
    try {
      const next = await request<MonitorState>('state')
      setState(next)
      setFailure('')
    } catch (error) {
      setFailure(errorMessage(error))
    }
  }, [])

  useEffect(() => {
    void refresh()
    let busy = false
    const timer = setInterval(() => {
      if (busy) return
      busy = true
      void refresh().finally(() => { busy = false })
    }, 1_000)
    return () => clearInterval(timer)
  }, [refresh])

  const revision = state?.revision
  const minute = Math.floor(Date.now() / 60_000)
  useEffect(() => {
    if (revision === undefined || page !== 'overview') return
    let current = true
    request<Timeline>('timeline').then((next) => { if (current) setTimeline(next) })
      .catch((error) => { if (current) setNotice({ text: errorMessage(error), issue: true }) })
    return () => { current = false }
  }, [minute, page, revision])

  useEffect(() => {
    if (!notice || notice.issue) return
    const timer = setTimeout(() => setNotice(null), 4_500)
    return () => clearTimeout(timer)
  }, [notice])

  useEffect(() => {
    function searchShortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'f') {
        event.preventDefault()
        setPage('history')
        requestAnimationFrame(() => document.querySelector<HTMLInputElement>('input[type="search"]')?.focus())
      }
    }
    window.addEventListener('keydown', searchShortcut)
    return () => window.removeEventListener('keydown', searchShortcut)
  }, [])

  function notify(text: string, issue = false) {
    setNotice({ text, issue })
  }

  async function action(method: string, args?: object) {
    setWorking(true)
    try {
      await request(method, args)
      await refresh()
    } catch (error) {
      notify(errorMessage(error), true)
    } finally {
      setWorking(false)
    }
  }

  function openHistory(view: View, site?: string, checkedAt?: string) {
    setFilters({ ...initialFilters, view, site: site ?? selectedSite, checked_at: checkedAt ?? null })
    setPage('history')
  }

  function selectSite(site: string) {
    setSelectedSite(site)
    setFilters((current) => ({ ...current, site, checked_at: null }))
  }

  function openExternal(url: string) {
    request('openLink', { url }).catch((error) => notify(errorMessage(error), true))
  }

  const mode = state?.scanStarted ? 'Scan in progress' : state?.schedule.enabled ? 'Schedule active'
    : state?.monitoring ? 'Monitoring active' : 'Monitoring paused'
  const timing = state?.scanStarted ? `Checking ${state.scanSites.join(', ')}`
    : state?.schedule.enabled ? `Next ${formatTime(state.schedule.next_run_at)}`
      : state?.monitoring ? `Next scan in ${countdown(state.intervalRemaining)}`
        : state ? `Automatic checks every ${state.interval} seconds` : 'Connecting to Python'

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand" aria-label="SASTRA Live Monitor">
        <span className="brand-mark"><Activity size={23} strokeWidth={2.25} /></span>
        <span className="brand-type"><strong>SASTRA</strong><small>Live Monitor</small></span>
      </div>
      <nav aria-label="Dashboard sections">
        {sections.map(({ id, label, icon: Icon }) => <button type="button" key={id}
          className={`nav-item ${page === id ? 'active' : ''}`} aria-current={page === id ? 'page' : undefined}
          title={label} aria-label={label} onClick={() => setPage(id)}>
          <Icon size={19} /><span>{label}</span>
        </button>)}
      </nav>
      <div className="sidebar-foot">
        <span className={`engine-light ${state && !failure ? 'ready' : ''}`} />
        <span>{failure ? 'Monitor disconnected' : state ? 'Python monitor ready' : 'Connecting…'}</span>
      </div>
    </aside>
    <main className="workspace">
      <header className="page-head">
        <div className="title-group"><h1>{section.title}</h1><p>{section.description}</p></div>
        <div className="headline-actions">
          <button type="button" className="button secondary theme-toggle"
            aria-label={theme === 'Dark' ? 'Switch to light mode' : 'Switch to dark mode'}
            title={theme === 'Dark' ? 'Light mode' : 'Dark mode'} disabled={!state || working}
            onClick={() => action('appearance', { value: theme === 'Dark' ? 'Light' : 'Dark' })}>
            {theme === 'Dark' ? <Sun size={19} /> : <Moon size={18} />}
          </button>
          <button type="button" className="button primary" disabled={!state || Boolean(state.scanStarted) || working}
            onClick={() => action('scanNow')}><Radio size={17} />{state?.scanStarted ? 'Scanning…' : 'Scan now'}</button>
        </div>
      </header>
      {failure && <div className="banner issue" role="alert"><CircleAlert size={18} /><span>{failure}</span>
        <button type="button" className="text-button" onClick={refresh}>Retry</button></div>}
      {!state && !failure && <div className="surface initial"><Activity size={23} /> Opening the local monitor…</div>}
      {state && page === 'overview' && <>
        <div className="monitor-strip">
          <div className="monitor-summary"><span className={`monitor-light ${state.monitoring || state.schedule.enabled || state.scanStarted ? 'active' : ''}`} />
            <strong>{mode}</strong><span className="timing">{timing}</span></div>
          {state.schedule.enabled
            ? <button type="button" className="button secondary" onClick={() => setPage('schedule')}><CalendarClock size={16} /> Manage schedule</button>
            : <button type="button" className="button secondary" disabled={working}
              onClick={() => action('setMonitoring', { enabled: !state.monitoring })}>
              {state.monitoring ? <Square size={14} /> : <Play size={15} />}
              {state.monitoring ? 'Stop monitoring' : 'Start monitoring'}
            </button>}
        </div>
        <Overview state={state} timeline={timeline} selectedSite={selectedSite} selectSite={selectSite}
          openHistory={openHistory} openExternal={openExternal} />
      </>}
      {state && page === 'history' && <History sites={state.sites} filters={filters}
        changeFilters={setFilters} revision={state.revision} openExternal={openExternal} notify={notify} />}
      {state && page === 'schedule' && <ScheduleSettings schedule={state.schedule} sites={state.sites} interval={state.interval}
        saved={(schedule) => setState((current) => current ? { ...current, schedule } : current)} notify={notify} />}
      {state && page === 'codex' && <CodexSettings notify={notify} />}
    </main>
    {notice && <div className={`toast ${notice.issue ? 'issue' : ''}`} role={notice.issue ? 'alert' : 'status'}>
      {notice.issue ? <CircleAlert size={18} /> : <CircleCheck size={18} />}<span>{notice.text}</span>
      <button type="button" className="icon-button" aria-label="Dismiss message" onClick={() => setNotice(null)}><X size={16} /></button>
    </div>}
  </div>
}

createRoot(document.getElementById('root')!).render(<App />)
