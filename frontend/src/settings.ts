import { BRAND } from './brand.ts'
import type { api } from './api.ts'

export const panels = [
  { id: 'preferences', section: 'Personal', label: 'Preferences' },
  { id: 'account', section: 'Personal', label: 'My account' },
  { id: 'storage', section: 'Library', label: 'Storage' },
  { id: 'sources', section: 'Library', label: 'Download sources' },
  { id: 'system', section: 'Server', label: 'System status' },
  { id: 'hub', section: 'Server', label: BRAND.displayName + ' Hub' },
  { id: 'audit', section: 'Server', label: 'Audit log' },
  { id: 'accounts', section: 'Administration', label: 'Accounts' },
  { id: 'groups', section: 'Administration', label: 'Access groups' },
  { id: 'keys', section: 'Administration', label: 'Agent keys' },
] as const

export type Panel = typeof panels[number]

export type Access = Awaited<ReturnType<typeof api.meAtoms>>

export function settingsPanels({ atoms }: Pick<Access, 'atoms'>, accountsEnabled: boolean) {
  return panels.filter(({ id, section }) => {
    if (!accountsEnabled && (id === 'account' || id === 'accounts' || id === 'groups')) return false
    if (id === 'audit') return atoms.includes('audit:read') || atoms.includes('settings:admin')
    if (section === 'Server') return atoms.includes('settings:admin')
    if (id === 'accounts' || id === 'groups') return atoms.includes('users:admin')
    if (id === 'keys') return atoms.includes('keys:admin')
    return section === 'Personal' || section === 'Library'
  })
}

const permissions: Record<string, string> = {
  'models:read': 'Browse the library',
  'models:download': 'Download models',
  'library:move': 'Move model copies',
  'library:delete': 'Delete model copies',
  'library:scan': 'Scan storage',
  'uploads:create': 'Create uploads',
  'uploads:manage': 'Manage uploads',
  'notes:write': 'Write notes',
  'hub:read': 'Browse ' + BRAND.displayName + ' Hub',
  'hub:pull': 'Download from ' + BRAND.displayName + ' Hub',
  'repo:read': 'View a repository',
  'repo:download': 'Download repository files',
  'repo:admin': 'Manage a repository',
  'repo:delete': 'Delete a repository',
  'users:admin': 'Manage accounts and groups',
  'settings:admin': 'View server configuration',
  'keys:admin': 'Manage agent keys',
  'audit:read': 'Read the audit log',
}

export function permissionLabel(id: string) {
  return permissions[id] ?? id
}

// Repository grants are assigned on an individual upload, even for a group.
export function groupPermissions(catalog: string[]) {
  return catalog.filter(id => !id.startsWith('repo:'))
}
