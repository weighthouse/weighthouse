import assert from 'node:assert/strict'
import test from 'node:test'

import { settingsPanels, groupPermissions, permissionLabel } from '../src/settings.ts'

function ids(role, atoms = [], accounts = true) {
  return settingsPanels({ role, atoms }, accounts).map(panel => panel.id)
}

test('personal preferences and library facts are available to every signed-in reader', () => {
  for (const role of ['viewer', 'member']) {
    assert.deepEqual(ids(role, ['models:read']), ['preferences', 'account', 'storage', 'sources'])
  }
})

test('delegated access to decisions does not imply server configuration access', () => {
  const audit = ids('viewer', ['audit:read'])
  assert.ok(audit.includes('audit'))
  assert.ok(!audit.includes('system') && !audit.includes('hub'))
  const operator = ids('member', ['settings:admin'])
  assert.ok(['system', 'hub', 'audit'].every(id => operator.includes(id)))
  assert.ok(!operator.includes('accounts'))
})

test('accountless libraries skip account administration and password forms', () => {
  const local = ids('admin', ['settings:admin', 'audit:read', 'users:admin', 'keys:admin'], false)
  assert.deepEqual(local, ['preferences', 'storage', 'sources', 'system', 'hub', 'audit', 'keys'])
})

test('all admin destinations are unique and the default is Preferences', () => {
  const admin = ids('admin', ['settings:admin', 'audit:read', 'users:admin', 'keys:admin'])
  assert.equal(admin[0], 'preferences')
  assert.equal(new Set(admin).size, 10)
  assert.equal(admin.length, 10)
})

test('group forms omit repository grants and retain unfamiliar permission IDs', () => {
  const input = ['repo:admin', 'models:download', 'repo:read', 'repo:delete', 'repo:download', 'future:read']
  assert.deepEqual(groupPermissions(input), ['models:download', 'future:read'])
  assert.equal(permissionLabel('models:download'), 'Download models')
  assert.equal(permissionLabel('future:read'), 'future:read')
})

test('account and key management appear independently when delegated', () => {
  const users = ids('viewer', ['users:admin'])
  assert.ok(users.includes('accounts') && users.includes('groups'))
  assert.ok(!users.includes('keys'))
  const keys = ids('member', ['keys:admin'])
  assert.ok(keys.includes('keys'))
  assert.ok(!keys.includes('groups') && !keys.includes('accounts'))
})
