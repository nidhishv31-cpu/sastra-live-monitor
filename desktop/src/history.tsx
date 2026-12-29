import { useEffect, useState } from 'react'
import { ArrowUpRight, ChevronLeft, ChevronRight, Download, Search, X } from 'lucide-react'
import { errorMessage, formatTime, request, views, type Filters, type LinkPage, type Site, type View } from './model'

export function History({ sites, filters, changeFilters, revision, openExternal, notify }: {
  sites: Site[]
  filters: Filters
  changeFilters: (filters: Filters) => void
  revision: number
  openExternal: (url: string) => void
  notify: (text: string, issue?: boolean) => void
}) {
  const [page, setPage] = useState(0)
  const [result, setResult] = useState<LinkPage | null>(null)
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  const [exporting, setExporting] = useState(false)

  useEffect(() => {
    let current = true
    const timer = setTimeout(() => {
      setLoading(true)
      request<LinkPage>('history', { ...filters, page })
        .then((data) => {
          if (!current) return
          setFailed(false)
          if (page > 0 && data.total <= page * data.size) setPage(Math.max(0, Math.ceil(data.total / data.size) - 1))
          else setResult(data)
        })
        .catch(() => {
          if (current) {
            setFailed(true)
            setResult(null)
          }
        })
        .finally(() => { if (current) setLoading(false) })
    }, 110)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [filters, page, revision])

  function change(patch: Partial<Filters>) {
    setPage(0)
    setLoading(true)
    changeFilters({ ...filters, ...patch })
  }

  function selectView(view: View) {
    change({ view, checked_at: view === 'Added' || view === 'Removed' ? filters.checked_at : null })
  }

  async function exportLinks() {
    setExporting(true)
    try {
      const count = await request<number | null>('exportCsv', filters)
      if (count !== null) notify(`Exported ${count.toLocaleString()} links.`)
    } catch (error) {
      notify(errorMessage(error), true)
    } finally {
      setExporting(false)
    }
  }

  const total = result?.total ?? 0
  const size = result?.size ?? 100
  const first = total ? page * size + 1 : 0
  const last = Math.min(total, first + (result?.links.length ?? 0) - 1)
  const message = failed ? 'Could not load link history.' : loading ? 'Loading links…'
    : filters.search || filters.days || filters.checked_at ? 'No links match these filters.'
    : filters.view === 'Unchanged' ? 'Unchanged links appear after two successful checks.'
    : filters.view === 'Found' ? 'Run a scan to find links on the selected website.'
    : `No ${filters.view.toLowerCase()} links recorded yet.`

  return <section className="surface history-panel">
    <header className="history-bar">
      <div className="view-tabs" role="group" aria-label="Link view">
        {views.map((view) => <button key={view} type="button" className={`view-tab ${filters.view === view ? 'active' : ''}`}
          aria-pressed={filters.view === view} onClick={() => selectView(view)}>{view}</button>)}
      </div>
      <button type="button" className="button secondary" disabled={!total || exporting || loading} onClick={exportLinks}>
        <Download size={17} /> {exporting ? 'Exporting…' : 'Export CSV'}
      </button>
    </header>
    <div className="filters">
      <label className="search-field"><Search size={17} />
        <input type="search" aria-label="Search link text and URLs" placeholder="Search link text or URL"
          value={filters.search} maxLength={500} onChange={(event) => change({ search: event.target.value })} />
      </label>
      <select aria-label="Website" value={filters.site ?? ''} onChange={(event) => change({ site: event.target.value || null, checked_at: null })}>
        <option value="">All websites</option>
        {sites.map((site) => <option value={site.site} key={site.site}>{site.site}</option>)}
      </select>
      <select aria-label="History period" value={filters.days ?? ''} onChange={(event) => change({ days: Number(event.target.value) || null })}>
        <option value="">Any time</option>
        <option value="1">Past 24 hours</option>
        <option value="7">Past 7 days</option>
        <option value="30">Past 30 days</option>
      </select>
    </div>
    {filters.checked_at && <div className="filter-chip">
      Check from {formatTime(filters.checked_at)}
      <button type="button" className="icon-button" aria-label="Clear check filter" onClick={() => change({ checked_at: null })}>
        <X size={14} />
      </button>
    </div>}
    <div className="table-scroll" aria-busy={loading}>
      <table className="links-table">
        <thead><tr><th scope="col">Link</th><th scope="col">Website</th>
          <th scope="col">{filters.view === 'Found' || filters.view === 'Unchanged' ? 'Last seen' : 'Detected'}</th></tr></thead>
        <tbody>
          {result?.links.map((link, index) => <tr key={`${link.site}-${link.url}-${link.checked_at}-${index}`}>
            <td><button type="button" className="table-link" onClick={() => openExternal(link.url)}>
              <span><strong>{link.label || link.url}</strong><small>{link.url}</small></span><ArrowUpRight size={16} />
            </button></td>
            <td>{link.site}</td><td><time dateTime={link.checked_at ?? undefined}>{formatTime(link.checked_at)}</time></td>
          </tr>)}
        </tbody>
      </table>
      {!result?.links.length && <p className="empty-line">{message}</p>}
    </div>
    <footer className="table-foot">
      <span>{total ? `${first.toLocaleString()}–${last.toLocaleString()} of ${total.toLocaleString()} links` : '0 links'}</span>
      <div>
        <button type="button" className="button secondary" disabled={page === 0 || loading} onClick={() => setPage(page - 1)}>
          <ChevronLeft size={16} /> Previous
        </button>
        <button type="button" className="button secondary" disabled={(page + 1) * size >= total || loading} onClick={() => setPage(page + 1)}>
          Next <ChevronRight size={16} />
        </button>
      </div>
    </footer>
  </section>
}
