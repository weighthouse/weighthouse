import { useEffect, useState } from 'react'
import { Navigate, NavLink, useNavigate, useParams } from 'react-router-dom'
import { BookOpen, Database, FileClock, HardDrive, KeyRound, Server, Settings2, UserRound, Users, UsersRound } from 'lucide-react'
import { api } from '../api'
import { BRAND } from '../brand.ts'
import { settingsPanels, type Access, type Panel } from '../settings.ts'
import type { User } from '../types'
import { AccountAdmin, AgentKeysAdmin, MyAccount } from './AccountPages'
import { GroupsAdmin } from './GroupsPages'
import { Preferences } from './Preferences'
import { SettingsData } from './SettingsData'
import { AuditPanel, HubPanel, SourcesPanel, StoragePanel, SystemPanel } from './ServerPanels'

const icons = {
  preferences: Settings2, account: UserRound, storage: HardDrive, sources: Database,
  system: Server, hub: BookOpen, audit: FileClock, accounts: Users, groups: UsersRound, keys: KeyRound,
}

type Props = {
  user: User
  onToast: (message: string, tone?: 'success' | 'error') => void
}

function PanelContent({ id, user, onToast, access }: Props & { access: Access; id: Panel['id'] }) {
  switch (id) {
    case 'preferences':
      return <SettingsData load={api.preferences}>{data =>
        <Preferences initial={data.preferences} onToast={onToast} />
      }</SettingsData>
    case 'account':
      return <MyAccount access={access} user={user} onToast={onToast} />
    case 'storage':
      return <StoragePanel admin={user.role === 'admin'} />
    case 'sources':
      return <SourcesPanel />
    case 'system':
      return <SystemPanel />
    case 'hub':
      return <HubPanel />
    case 'audit':
      return (
        <AuditPanel
          canRead={access.atoms.includes('audit:read')}
          canViewStatus={access.atoms.includes('settings:admin')}
        />
      )
    case 'accounts':
    case 'groups':
    case 'keys':
      return (
        <SettingsData load={api.users}>
          {({ items }, refresh) => {
            const props = { user, users: items, onToast }
            if (id === 'groups') return <GroupsAdmin {...props} />
            if (id === 'keys') return <AgentKeysAdmin {...props} />
            return <AccountAdmin {...props} onUsersChanged={refresh} />
          }}
        </SettingsData>
      )
  }
}

type PageProps = Props & { accountsEnabled: boolean }

export function SettingsPage(props: PageProps) {
  return (
    <SettingsData key={props.user.id} load={api.meAtoms}>
      {access => <SettingsLayout {...props} access={access} />}
    </SettingsData>
  )
}

function SettingsLayout({ user, onToast, accountsEnabled, access }: PageProps & { access: Access }) {
  const { panel } = useParams()
  const navigate = useNavigate()
  const [version, setVersion] = useState('')
  useEffect(() => {
    let active = true
    api.health()
      .then(health => { if (active) setVersion(health.version) })
      .catch(() => { /* Keep Settings usable if health is unavailable. */ })
    return () => { active = false }
  }, [])

  const available = settingsPanels(access, accountsEnabled)
  const active = available.find(item => item.id === panel)
  const sections = [...new Set(available.map(item => item.section))]
  useEffect(() => { window.scrollTo(0, 0) }, [panel])

  if (!active) return <Navigate to="/settings/preferences" replace />
  return (
    <div className="settings-layout">
      <nav className="settings-nav" aria-label="Settings">
        {sections.map(section => (
          <div className="settings-section-links" key={section}>
            <h2>{section}</h2>
            {available.filter(item => item.section === section).map(item => {
              const Icon = icons[item.id]
              return (
                <NavLink key={item.id} to={'/settings/' + item.id}>
                  <Icon size={16} aria-hidden="true" /> {item.label}
                </NavLink>
              )
            })}
          </div>
        ))}
        <label className="settings-switch">
          Settings
          <select value={active.id} onChange={event => navigate('/settings/' + event.target.value)}>
            {sections.map(section => (
              <optgroup key={section} label={section}>
                {available.filter(item => item.section === section).map(item => (
                  <option key={item.id} value={item.id}>{item.label}</option>
                ))}
              </optgroup>
            ))}
          </select>
        </label>
      </nav>

      <section className="settings-content" aria-labelledby="settings-heading">
        <header className="page-heading">
          <div>
            <p className="settings-context">Settings / {active.section}</p>
            <h1 id="settings-heading">{active.label}</h1>
          </div>
        </header>
        <PanelContent access={access} key={active.id} id={active.id} user={user} onToast={onToast} />
        <footer className="runtime-line">
          <span>{BRAND.displayName}{version && ' ' + version}</span>
          <span className="sep">/</span>
          <a href="https://toks.love" target="_blank" rel="noreferrer" className="quiet-link">Copyright 2026 toks.love</a>
        </footer>
      </section>
    </div>
  )
}
