import { useMemo, useState } from 'react'
import { Activity, ArrowUpRight, ChevronRight, Clock3, Globe2, Minus, Plus, Radio } from 'lucide-react'
import { clockTime, formatTime, statusTone, type MonitorState, type Sample, type Site, type Timeline, type View } from './model'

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
  if (state.scanStarted && (!site.checked_at || site.checked_at < state.scanStarted)) return 'Checking'
  return site.status
}

export function Overview({ state, timeline, openHistory, openExternal }: {
  state: MonitorState
  timeline: Timeline | null
  openHistory: OpenHistory
  openExternal: (url: string) => void
}) {
  const [selectedSite, setSelectedSite] = useState('Homepage')
  const [selectedCheck, setSelectedCheck] = useState<Sample | null>(null)
  const [selectedBucket, setSelectedBucket] = useState<Sample[]>([])
  const { start, end, sites } = useMemo(() => hourBuckets(timeline), [timeline])
  const site = state.sites.find((item) => item.site === selectedSite) ?? state.sites[0]
  const latest = [...(timeline?.samples ?? [])].reverse().find((sample) => sample.site === site?.site)
  const inspected = selectedCheck ?? latest
  const response = inspected ? inspected.response_ms : site?.response_ms
  const httpCode = inspected ? inspected.http_code : site?.http_code
  const recent = (timeline?.samples ?? []).slice(-5).reverse()
  const online = state.sites.filter((item) => item.status === 'Online').length
  const checked = state.sites.filter((item) => item.status).length

  function inspect(sample: Sample, bucket: Sample[] = []) {
    setSelectedSite(sample.site)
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
              <button type="button" className="site-name" onClick={() => {
                setSelectedSite(item.site)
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
    <section className="surface recent" aria-label="Recent checks">
      <header className="section-head">
        <div><h2><Radio size={17} /> Recent checks</h2></div>
        <button type="button" className="text-button" onClick={() => openHistory('Added')}>
          Link history <ChevronRight size={16} />
        </button>
      </header>
      {recent.length ? <div className="recent-list">
        {recent.map((sample) => <button key={sample.id} type="button" className="recent-item" onClick={() => inspect(sample)}>
          <Status status={sample.status} />
          <strong>{sample.site}</strong>
          <span>{sample.status !== 'Online' ? 'Links unavailable'
            : sample.added || sample.removed ? `+${sample.added} / −${sample.removed} links` : 'No link changes'}</span>
          <time dateTime={sample.checked_at}>{formatTime(sample.checked_at)}</time>
          <ChevronRight size={15} />
        </button>)}
      </div> : <p className="empty-line">Run a scan to start recording website activity.</p>}
    </section>
  </>
}
