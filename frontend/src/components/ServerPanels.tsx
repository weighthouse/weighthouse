import { AlertCircle, Check, RefreshCw } from 'lucide-react'
import { api } from '../api'
import { BRAND } from '../brand.ts'
import type { Health } from '../types'
import { formatBytes } from '../utils'
import { SettingRow as Row } from './SettingRow'
import { SettingsData } from './SettingsData'

function Refresh({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" className="secondary-button compact" onClick={onClick}>
      <RefreshCw size={13} aria-hidden="true" /> Refresh
    </button>
  )
}

function State({ enabled }: { enabled: boolean }) {
  return enabled
    ? <span className="state ok"><Check size={14} aria-hidden="true" /> Enabled</span>
    : <span className="state">Disabled</span>
}

function databaseName(health: Health) {
  return health.database_backend === 'postgresql' ? 'PostgreSQL' : 'SQLite'
}

function sourcesSummary(health: Health) {
  const sources = health.sources?.filter(source => source.enabled)
  return sources?.map(source => source.display_name).join(', ') || 'Closed library / No upstream sources'
}

async function loadStorage() {
  const [health, locations] = await Promise.all([api.health(), api.locations()])
  return { health, locations }
}

export function StoragePanel({ admin }: { admin: boolean }) {
  return (
    <SettingsData load={loadStorage}>
      {({ health, locations }, refresh) => {
        const { storage, library_db: backup, object_storage: remote } = health
        return (
          <>
            <section className="settings-section">
              <div className="s-head"><h2>Primary storage</h2><Refresh onClick={refresh} /></div>
              <div className="settings-rows">
                <Row k="Cache path" v={<code>{storage.path}</code>} />
                <Row k="Write access" v={storage.writable
                  ? <span className="state ok"><Check size={14} /> Writable</span>
                  : <span className="state bad"><AlertCircle size={14} /> Not writable</span>} />
                <Row k="Free space" v={formatBytes(storage.free_bytes) + ' of ' + formatBytes(storage.total_bytes)} />
                {remote.enabled && (
                  <Row k="Object storage" v={<>
                    <code>s3://{remote.bucket}/{remote.prefix}</code>{' '}
                    <span className={remote.connected ? 'state ok' : 'state bad'}>
                      {remote.connected ? 'Connected' : 'Unavailable'}
                    </span>
                    {!remote.connected && admin && <span> {remote.error}</span>}
                  </>} />
                )}
                {admin && health.layout_migration_pending && (
                  <Row k="Directory layout" v="Some copies use the original folder layout. Both layouts work side by side. Reorganizing is optional." />
                )}
              </div>
            </section>
            <section className="settings-section">
              <div className="s-head"><h2>Locations</h2></div>
              <div className="settings-rows">
                {locations.items.map(item => (
                  <Row key={item.name} k={item.name} v={<code>{item.root}</code>}
                    act={item.name === locations.primary ? <span className="state">Primary</span> : null} />
                ))}
              </div>
            </section>
            <details className="settings-disclosure">
              <summary>Database details / {databaseName(health)}</summary>
              <div className="settings-rows">
                <Row k="Metadata database" v={databaseName(health)} />
                {admin && backup?.legacy_file && <Row k="Original backup" v={<>
                  <code>{backup.legacy_file}</code>
                  {backup.legacy_bytes != null && ' / ' + formatBytes(backup.legacy_bytes)}
                  {backup.legacy_mtime != null && ' / ' + new Date(backup.legacy_mtime * 1000).toLocaleDateString()}
                  <br />The original database was kept when the library was copied to <code>{backup.active_file}</code>.
                </>} />}
              </div>
            </details>
          </>
        )
      }}
    </SettingsData>
  )
}

export function SourcesPanel() {
  return (
    <SettingsData load={api.health}>
      {(health, refresh) => (
        <>
          <div className="s-head">
            <p className="s-desc">The library searches and downloads models from enabled sources.</p>
            <Refresh onClick={refresh} />
          </div>
          {!health.sources?.some(source => source.enabled) && (
            <p className="settings-note">Closed library / Stored copies remain available. Upstream searches and downloads are off.</p>
          )}
          {health.sources?.map(source => (
            <section key={source.id} className="settings-section">
              <div className="s-head">
                <h2>{source.display_name}{source.id === health.primary_source && source.enabled && ' / Primary'}</h2>
                <State enabled={source.enabled} />
              </div>
              <div className="settings-rows">
                <Row k="Endpoint" v={<code>{source.endpoint || 'Auto-detect'}</code>} />
                <Row k="Provider" v={source.provider} />
                <Row k="Default revision" v={<code>{source.capabilities.default_revision}</code>} />
                <Row k="Access token" v={source.token_configured ? 'Configured' : 'Not configured'} />
              </div>
            </section>
          ))}
        </>
      )}
    </SettingsData>
  )
}

async function loadSystem() {
  const [health, status] = await Promise.all([api.health(), api.serverStatus()])
  return { health, status }
}

export function SystemPanel() {
  return (
    <SettingsData load={loadSystem}>
      {({ health, status }, refresh) => (
        <>
          <section className="settings-section">
            <div className="s-head"><h2>Server</h2><Refresh onClick={refresh} /></div>
            <div className="settings-rows">
              <Row k="Application" v={health.app + ' / ' + health.version} />
              <Row k="Database" v={databaseName(health) + (status.database_connected ? ' / Connected' : ' / Unavailable')} />
              <Row k="Primary storage" v={health.storage.writable ? 'Writable' : 'Not writable'} />
              <Row k="Object storage" v={!health.object_storage.enabled ? 'Disabled' : health.object_storage.connected ? 'Connected' : 'Unavailable'} />
              <Row k="Download sources" v={sourcesSummary(health)} />
              <Row k={BRAND.displayName + ' Hub'} v={<State enabled={status.hub.enabled} />} />
              <Row k="Audit log" v={<State enabled={status.audit.enabled} />} />
            </div>
          </section>
          <section className="settings-section">
            <div className="s-head"><h2>Transfer limits</h2></div>
            <div className="settings-rows">
              <Row k="Concurrent downloads" v={status.downloads.concurrent} />
              <Row k="Workers per download" v={status.downloads.workers} />
              <Row k="Maximum attempts" v={status.downloads.attempts} />
              <Row k="Retry interval" v={status.downloads.retry_seconds + ' seconds'} />
              <Row k="Xet transfers" v={<State enabled={status.downloads.xet} />} />
              <Row k="Upload limit" v={formatBytes(health.max_upload_size_bytes)} />
              <Row k="Upload chunk size" v={formatBytes(health.upload_chunk_bytes)} />
            </div>
          </section>
          <section className="settings-section">
            <div className="s-head"><h2>Authentication</h2></div>
            <div className="settings-rows">
              <Row k="Local accounts" v={<State enabled={health.accounts_enabled} />} />
              <Row k="Session lifetime" v={status.auth.session_hours + ' hours'} />
              <Row k="Secure cookies" v={<State enabled={status.auth.secure_cookies} />} />
              <Row k="Origin check" v={<State enabled={status.auth.origin_check} />} />
            </div>
          </section>
        </>
      )}
    </SettingsData>
  )
}

function Configuration({ file, children }: { file: string; children: React.ReactNode }) {
  return (
    <p className="settings-note">
      Configure {children} in the server environment and restart the service.{' '}
      <a href={'https://github.com/' + BRAND.slug + '/' + BRAND.slug + '/blob/main/docs/' + file + '.md'}
        target="_blank" rel="noreferrer">Read the guide ↗</a>
    </p>
  )
}

export function HubPanel() {
  return (
    <SettingsData load={api.serverStatus}>
      {({ hub }, refresh) => (
        <>
          <div className="s-head">
            <p className="s-desc">Compatible clients can pull stored models directly from this library.</p>
            <Refresh onClick={refresh} />
          </div>
          <div className="settings-rows">
            <Row k="Serving" v={<State enabled={hub.enabled} />} />
            <Row k="Configured providers" v={hub.providers.join(', ') || 'None'} />
            {hub.enabled && hub.providers.length > 0 && <>
              <Row k="This server" v={<code>{window.location.origin}</code>} />
              <Row k="Agent key scopes" v={<><code>hub:read</code> for the catalog / <code>hub:pull</code> for files</>} />
            </>}
          </div>
          <Configuration file="hub"><code>HUB_ENABLED</code> and <code>HUB_PROVIDERS</code></Configuration>
        </>
      )}
    </SettingsData>
  )
}

function RecentDecisions() {
  return (
    <section className="settings-section">
      <SettingsData load={api.auditEvents}>
        {({ items }, refresh) => (
          <>
            <div className="s-head"><h2>Recent decisions</h2><Refresh onClick={refresh} /></div>
            {items.length === 0 ? <p className="s-desc">No decisions recorded yet.</p> :
              items.map(event => (
                <details className="audit-entry" key={event.seq}>
                  <summary>
                    <span className={event.outcome === 'allow' ? 'good-text' : 'danger-text'}>{event.outcome}</span>
                    <code>{event.action}</code>
                    <span>{event.principal_kind} / {event.principal_id || 'Unknown'}</span>
                    <time dateTime={event.occurred_at}>{new Date(event.occurred_at).toLocaleString()}</time>
                  </summary>
                  <div className="settings-rows">
                    <Row k="Resource" v={event.resource || '—'} />
                    <Row k="Reason" v={event.reason || '—'} />
                    <Row k="Client IP" v={event.client_ip || '—'} />
                    <Row k="Request ID" v={event.request_id || '—'} />
                  </div>
                </details>
              ))
            }
          </>
        )}
      </SettingsData>
    </section>
  )
}

export function AuditPanel({ canRead, canViewStatus }: { canRead: boolean; canViewStatus: boolean }) {
  if (!canViewStatus) return canRead ? <RecentDecisions /> : null
  return (
    <SettingsData load={api.serverStatus}>
      {({ audit }, refresh) => (
        <>
          <div className="s-head">
            <p className="s-desc">The audit log records access decisions for users and agent keys.</p>
            {(!audit.enabled || !canRead) && <Refresh onClick={refresh} />}
          </div>
          <div className="settings-rows">
            <Row k="Logging" v={<State enabled={audit.enabled} />} />
            <Row k="Configured retention" v={audit.retention_days + (audit.retention_days === 1 ? ' day' : ' days')} />
            <Row k="JSON lines on stdout" v={<State enabled={audit.stdout} />} />
          </div>
          <Configuration file="enterprise"><code>AUDIT_LOG_ENABLED</code>, <code>AUDIT_RETENTION_DAYS</code> and <code>AUDIT_LOG_STDOUT</code></Configuration>
          {audit.enabled && canRead && <RecentDecisions />}
        </>
      )}
    </SettingsData>
  )
}
