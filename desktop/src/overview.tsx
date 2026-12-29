import { useEffect, useMemo, useState } from 'react'
import { Activity, ArrowUpRight, ChevronRight, Clock3, Globe2, ListFilter, Minus, Plus } from 'lucide-react'
import {
  clockTime, formatTime, request, statusTone, type LinkPage, type MonitorState,
  type Sample, type Site, type Timeline, type View,
} from './model'

const BUCKETS = 24
type OpenHistory = (view: View, site?: string, checkedAt?: string) => void

function Status({ status }: { status: string | null }) {
  return <span className={`status ${statusTone(status)}`}><i />{status ?? 'Waiting'}</span>
}

function hourBuckets(timeline: Timeline | null) {
  const start = timeline ? Date.parse(timeline.from) : Date.now() - 86_400_000
  const end = timeline ? Date.parse(timeline.until) : start + 86_400_000
  const width = (end - start) / BUCKETS
  const sites = new Map<string, Sample[][]>()
  for (const sample of timeline?.samples ?? []) {
    const index = Math.floor((Date.parse(sample.checked_at) - start) / width)
    if (index < 0 || index > BUCKETS) continue
    if (!sites.has(sample.site)) sites.set(sample.site, Array.from({ length: BUCKETS }, () => []))
    sites.get(sample.site)?.[Math.min(index, BUCKETS - 1)].push(sample)
  }
  return { start, end, sites }
}

function visibleStatus(site: Site, state: MonitorState) {
  if (state.scanErrors[site.site]) return 'App error'
  if (state.scanStarted && state.scanSites.includes(site.site)
    && (!site.checked_at || site.checked_at < state.scanStarted)) return 'Checking'
  return site.status
}

const visibleChanges = 5

function SiteScanChanges({ site, checkedAt, status, openHistory, openExternal }: {
  site: string
  checkedAt: string | null
  status: string | null
  openHistory: OpenHistory
  openExternal: (url: string) => void
}) {
  const [changes, setChanges] = useState<{ Added: LinkPage; Removed: LinkPage } | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (!checkedAt || status !== 'Online') return
    let current = true
    const filters = { site, checked_at: checkedAt }
    Promise.all([
      request<LinkPage>('history', { ...filters, view: 'Added' }),
      request<LinkPage>('history', { ...filters, view: 'Removed' }),
    ]).then(([Added, Removed]) => {
      if (current) setChanges({ Added, Removed })
    }).catch(() => {
      if (current) setFailed(true)
    })
    return () => { current = false }
  }, [site, checkedAt, status])

  const empty = !checkedAt ? 'Run a scan to see changes for this website.'
    : status !== 'Online' ? 'This check failed. The saved links will be compared after the next successful scan.'
      : failed ? 'Could not load changes for this check.' : null

  return <section className="surface site-changes" aria-label={`${site} scan changes`}>
    <header className="section-head">
      <div>
        <h2><ListFilter size={17} /> {site} changes</h2>
        {checkedAt && <p>Check from <time dateTime={checkedAt}>{formatTime(checkedAt)}</time></p>}
      </div>
      <button type="button" className="text-button" onClick={() => openHistory('Added', site)}>
        Site history <ChevronRight size={16} />
      </button>
    </header>
    {empty ? <p className="empty-line">{empty}</p> : <div className="change-columns" aria-busy={!changes}>
      {(['Added', 'Removed'] as const).map((view) => {
        const result = changes?.[view]
        const added = view === 'Added'
        return <section key={view} className="change-column" aria-label={`${view} links`}>
          <header className={`change-heading ${added ? 'change-added' : 'change-removed'}`}>
            {added ? <Plus size={16} /> : <Minus size={16} />}
            <h3>{view}</h3>
            {result && <span>{result.total.toLocaleString()}</span>}
          </header>
          {!result ? <p className="change-empty">Loading changes…</p>
            : result.links.length ? <ul className="change-list">
              {result.links.slice(0, visibleChanges).map((link, index) => <li key={`${link.url}-${index}`}>
                <button type="button" className="table-link" onClick={() => openExternal(link.url)}>
                  <span><strong>{link.label || link.url}</strong><small>{link.url}</small></span>
                  <ArrowUpRight size={14} />
                </button>
              </li>)}
            </ul> : <p className="change-empty">No links {view.toLowerCase()} in this check.</p>}
          {result && result.total > visibleChanges && checkedAt &&
            <button type="button" className="text-button" onClick={() => openHistory(view, site, checkedAt)}>
              View all {result.total.toLocaleString()} {view.toLowerCase()} <ChevronRight size={15} />
            </button>}
        </section>
      })}
    </div>}
  </section>
}

export function Overview({ state, timeline, selectedSite, selectSite, openHistory, openExternal }: {
  state: MonitorState
  timeline: Timeline | null
  selectedSite: string
  selectSite: (site: string) => void
  openHistory: OpenHistory
  openExternal: (url: string) => void
}) {
  const [selectedCheck, setSelectedCheck] = useState<Sample | null>(null)
  const [selectedBucket, setSelectedBucket] = useState<Sample[]>([])
  const { start, end, sites } = useMemo(() => hourBuckets(timeline), [timeline])
  const site = state.sites.find((item) => item.site === selectedSite) ?? state.sites[0]
  const latest = timeline?.samples.findLast((sample) =>
    sample.site === site?.site && sample.checked_at === site.checked_at)
  const inspected = selectedCheck ?? latest
  const response = inspected ? inspected.response_ms : site?.response_ms
  const httpCode = inspected ? inspected.http_code : site?.http_code
  const checkedAt = selectedCheck?.checked_at ?? site?.checked_at ?? null
  const checkedStatus = selectedCheck?.status ?? site?.status ?? null
  const online = state.sites.filter((item) => item.status === 'Online').length
  const checked = state.sites.filter((item) => item.status).length

  function inspect(sample: Sample, bucket: Sample[] = []) {
    selectSite(sample.site)
    setSelectedCheck(sample)
    setSelectedBucket(bucket)
  }

  return <>
    <div className="overview-grid">
      <section className="surface timeline" aria-label="Website scan timeline">
        <header className="section-head">
          <div>
            <h2><Activity size={19} /> Website activity</h2>
            <p>Select a check to see what changed.</p>
          </div>
          <span className="range"><Clock3 size={14} /> Last 24 hours</span>
        </header>
        <div className="timeline-rows">
          {state.sites.map((item) => {
            const buckets = sites.get(item.site) ?? Array.from({ length: BUCKETS }, () => [])
            return <div className={`timeline-row ${site?.site === item.site ? 'current' : ''}`} key={item.site}>
              <button type="button" className="site-name" aria-pressed={site?.site === item.site}
                onClick={() => {
                selectSite(item.site)
                setSelectedCheck(null)
                setSelectedBucket([])
              }}>
                <strong>{item.site}</strong>
                <Status status={visibleStatus(item, state)} />
              </button>
              <div className="track">
                {buckets.map((samples, index) => {
                  const changed = samples.findLast((sample) => sample.added || sample.removed)
                  const outage = samples.findLast((sample) => sample.status !== 'Online')
                  const sample = changed ?? outage ?? samples.at(-1)
                  if (!sample) return <span className="track-cell empty" key={index} />
                  const description = `${item.site}, ${formatTime(sample.checked_at)}, ${sample.status}, ${samples.length} checks in this hour`
                    + (sample.added || sample.removed ? `, ${sample.added} added, ${sample.removed} removed` : '')
                  const height = 22 + Math.min(68, (sample.response_ms ?? 140) / 11)
                  const active = samples.some((entry) => entry.id === inspected?.id)
                  return <button type="button" key={index}
                    className={`track-cell ${outage ? 'issue' : statusTone(sample.status)} ${active ? 'picked' : ''}`}
                    title={description} aria-label={description} aria-pressed={active}
                    onClick={() => inspect(sample, samples)}>
                    <span className="pulse-bar" style={{ height: `${height}%` }} />
                    {changed && <i className="change-mark" />}
                  </button>
                })}
              </div>
              <span className="latency" title="Latest response time">
                {item.response_ms === null ? '—' : <>{item.response_ms.toLocaleString()} <small>ms</small></>}
              </span>
            </div>
          })}
          <div className="time-axis" aria-hidden="true">
            {[0, 0.25, 0.5, 0.75, 1].map((part) =>
              <span key={part}>{part === 1 ? 'Now' : clockTime(start + (end - start) * part)}</span>)}
          </div>
        </div>
        <footer className="chart-foot">
          <div className="legend">
            <span><i className="legend-item online" /> Online</span>
            <span><i className="legend-item outage" /> Failed check</span>
            <span><i className="legend-item change" /> Links changed</span>
          </div>
          <span>{checked ? `${online} of ${state.sites.length} online` : 'Waiting for the first scan'}</span>
        </footer>
      </section>
      <section className="surface inspector" aria-label="Check details">
        <div className="inspector-top">
          <span className="icon-chip"><Globe2 size={21} /></span>
          <span className="muted">{selectedCheck ? 'Selected check' : 'Latest check'}</span>
        </div>
        <h2>{site?.site ?? 'Website details'}</h2>
        {site && <button type="button" className="external site-url" onClick={() => openExternal(site.url)}>
          {new URL(site.url).hostname}<ArrowUpRight size={14} />
        </button>}
        {selectedBucket.length > 1 && <select className="hour-checks" aria-label="Checks in this hour"
          value={selectedCheck?.id} onChange={(event) => {
            const entry = selectedBucket.find((sample) => sample.id === Number(event.target.value))
            if (entry) setSelectedCheck(entry)
          }}>
          {[...selectedBucket].reverse().map((sample) => <option value={sample.id} key={sample.id}>
            {clockTime(Date.parse(sample.checked_at))} · {sample.status}
            {sample.added || sample.removed ? ` · +${sample.added} / −${sample.removed}` : ''}
          </option>)}
        </select>}
        <dl className="check-details">
          <div><dt>Status</dt><dd><Status status={selectedCheck?.status ?? (site ? visibleStatus(site, state) : null)} /></dd></div>
          <div><dt>Response</dt><dd>{response != null ? `${response.toLocaleString()} ms` : '—'}</dd></div>
          {httpCode != null && <div><dt>HTTP status</dt><dd>{httpCode}</dd></div>}
          <div><dt>Checked</dt><dd>{formatTime(inspected?.checked_at ?? site?.checked_at ?? null)}</dd></div>
        </dl>
        {(inspected?.detail || (site && state.scanErrors[site.site])) && <p className="check-error">
          {inspected?.detail || (site && state.scanErrors[site.site])}
        </p>}
        <div className="check-actions">
          <button type="button" className="small-link" disabled={!site} title="Links from the last successful check"
            onClick={() => openHistory('Found', site?.site)}>
            {site?.link_count != null ? `${site.link_count.toLocaleString()} found` : 'Found links'}
            <ChevronRight size={13} />
          </button>
          <button type="button" className="small-link positive" disabled={!inspected?.added}
            onClick={() => openHistory('Added', site?.site, inspected?.checked_at)}
            aria-label={`${inspected?.added ?? 0} added links`}><Plus size={14} />{inspected?.added ?? 0}</button>
          <button type="button" className="small-link negative" disabled={!inspected?.removed}
            onClick={() => openHistory('Removed', site?.site, inspected?.checked_at)}
            aria-label={`${inspected?.removed ?? 0} removed links`}><Minus size={14} />{inspected?.removed ?? 0}</button>
        </div>
      </section>
    </div>
    {site && <SiteScanChanges key={`${site.site}:${checkedAt ?? ''}`} site={site.site} checkedAt={checkedAt}
      status={checkedStatus} openHistory={openHistory} openExternal={openExternal} />}
  </>
}
