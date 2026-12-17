import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { Check, ChevronDown, ChevronRight, LoaderCircle, Plus, Trash2, Users, X } from 'lucide-react'

import { api } from '../api'
import { groupPermissions, permissionLabel } from '../settings.ts'
import type { GroupRecord, User } from '../types'

type ToastHandler = (message: string, tone?: 'success' | 'error') => void

const ATOM_FAMILIES: { prefix: string; label: string }[] = [
  { prefix: 'models:', label: 'Library' },
  { prefix: 'library:', label: 'Library' },
  { prefix: 'uploads:', label: 'Uploads' },
  { prefix: 'notes:', label: 'Library' },
  { prefix: 'hub:', label: 'Hub' },
  { prefix: 'users:', label: 'Administration' },
  { prefix: 'settings:', label: 'Administration' },
  { prefix: 'keys:', label: 'Administration' },
  { prefix: 'audit:', label: 'Administration' },
]

function atomFamily(atom: string) {
  const family = ATOM_FAMILIES.find((entry) => atom.startsWith(entry.prefix))
  return family ? family.label : 'Other'
}

export function GroupsAdmin({
  users,
  onToast,
}: {
  users: User[]
  onToast: ToastHandler
}) {
  const [groups, setGroups] = useState<GroupRecord[]>([])
  const [atomCatalog, setAtomCatalog] = useState<string[]>([])
  const [showCreate, setShowCreate] = useState(false)
  const [loadFailed, setLoadFailed] = useState(false)
  const [loading, setLoading] = useState(true)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [creating, setCreating] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editName, setEditName] = useState('')
  const [editDescription, setEditDescription] = useState('')
  const [editPicked, setEditPicked] = useState<Set<string>>(new Set())
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    setLoadFailed(false)
    Promise.all([api.groups(), api.atoms()])
      .then(([groupsPayload, atomsPayload]) => {
        setGroups(groupsPayload.items)
        setAtomCatalog(groupPermissions(atomsPayload.items))
      })
      .catch(() => setLoadFailed(true))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    load()
  }, [load])

  function closeForm() {
    setName('')
    setDescription('')
    setPicked(new Set())
    setShowCreate(false)
  }

  const atomsByFamily = useMemo(() => {
    const families = new Map<string, string[]>()
    for (const { label } of ATOM_FAMILIES) families.set(label, [])
    for (const atom of atomCatalog) {
      const family = atomFamily(atom)
      const list = families.get(family) || []
      list.push(atom)
      families.set(family, list)
    }
    return [...families.entries()].filter(([, items]) => items.length > 0)
  }, [atomCatalog])

  function toggle(set: Set<string>, value: string, checked: boolean) {
    const next = new Set(set)
    if (checked) next.add(value)
    else next.delete(value)
    return next
  }

  async function createGroup(event: FormEvent) {
    event.preventDefault()
    setCreating(true)
    try {
      await api.createGroup({ name: name.trim(), description: description.trim(), atoms: [...picked] })
      closeForm()
      onToast('Group created.')
      load()
    } catch (reason) {
      onToast(reason instanceof Error ? reason.message : 'Unable to create the group.', 'error')
    } finally {
      setCreating(false)
    }
  }

  function beginEdit(group: GroupRecord) {
    setEditingId(group.id)
    setEditName(group.name)
    setEditDescription(group.description)
    setEditPicked(new Set(groupPermissions(group.atoms)))
  }

  async function saveEdit(group: GroupRecord) {
    setBusy(true)
    try {
      await api.updateGroup(group.id, {
        name: editName.trim(),
        description: editDescription.trim(),
        atoms: [...editPicked],
      })
      setEditingId(null)
      onToast(`${group.name} updated.`)
      load()
    } catch (reason) {
      onToast(reason instanceof Error ? reason.message : 'Unable to update the group.', 'error')
    } finally {
      setBusy(false)
    }
  }

  async function deleteGroup(group: GroupRecord) {
    if (!window.confirm(`Delete the group "${group.name}"? Members immediately lose permissions granted by this group.`)) return
    try {
      await api.deleteGroup(group.id)
      onToast(`${group.name} deleted.`)
      load()
    } catch (reason) {
      onToast(reason instanceof Error ? reason.message : 'Unable to delete the group.', 'error')
    }
  }

  async function addMember(group: GroupRecord, userId: string) {
    if (!userId) return
    try {
      await api.addGroupMember(group.id, userId)
      load()
    } catch (reason) {
      onToast(reason instanceof Error ? reason.message : 'Unable to add the member.', 'error')
    }
  }

  async function removeMember(group: GroupRecord, userId: string) {
    try {
      await api.removeGroupMember(group.id, userId)
      load()
    } catch (reason) {
      onToast(reason instanceof Error ? reason.message : 'Unable to remove the member.', 'error')
    }
  }

  function toggleExpanded(id: string) {
    setExpanded((current) => toggle(current, id, !current.has(id)))
  }

  function permissionPicker(active: Set<string>, onChange: (next: Set<string>) => void) {
    return (
      <fieldset className="permission-picker">
        <legend>Permissions ({active.size} selected)</legend>
        <p className="s-desc">Members gain these permissions in addition to their role. Use Uploads for individual repository grants.</p>
        {atomsByFamily.map(([family, atoms]) => (
          <div key={family} className="permission-family">
            <span className="permission-family-label">{family}</span>
            {atoms.map((atom) => (
              <label key={atom} className="permission-option">
                <input
                  type="checkbox"
                  checked={active.has(atom)}
                  onChange={(event) => onChange(toggle(active, atom, event.target.checked))}
                />
                <span>{permissionLabel(atom)}<code>{atom}</code></span>
              </label>
            ))}
          </div>
        ))}
      </fieldset>
    )
  }

  return (
    <div className="settings-section" id="groups">
      <div className="s-head">
        <p className="s-desc">Give a set of accounts the same permissions.</p>
        {!loading && !loadFailed && !showCreate && editingId === null && (
          <button className="secondary-button compact" onClick={() => setShowCreate(true)}>
            <Plus size={15} /> Create group
          </button>
        )}
      </div>

      {loadFailed ? (
        <p role="alert">Could not load groups. <button className="secondary-button compact" onClick={load}>Retry</button></p>
      ) : loading ? (
        <div className="empty-compact">Loading groups…</div>
      ) : (
        <>
          {showCreate && (
            <form className="inline-form settings-form" onSubmit={createGroup}>
              <div className="field">
                <label className="field-label" htmlFor="group-new-name">Group name</label>
                <input
                  id="group-new-name"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="engineering"
                  maxLength={60}
                  required
                />
              </div>
              <div className="field">
                <label className="field-label" htmlFor="group-new-description">Description</label>
                <input
                  id="group-new-description"
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="Platform engineering"
                  maxLength={500}
                />
              </div>
              {permissionPicker(picked, setPicked)}
              <div className="form-actions">
                <button className="secondary-button" disabled={creating || !name.trim()}>
                  {creating ? <LoaderCircle size={15} className="spin" /> : <Plus size={15} />}
                  Create group
                </button>
                <button type="button" className="secondary-button" disabled={creating} onClick={closeForm}>Cancel</button>
              </div>
            </form>
          )}
          {groups.map((group) => {
            const isOpen = expanded.has(group.id)
            const isEditing = editingId === group.id
            return (
              <div key={group.id} className="group-card">
                <div className="group-head">
                  <button type="button" className="group-toggle" aria-expanded={isOpen} onClick={() => toggleExpanded(group.id)}>
                    {isOpen ? <ChevronDown size={14} aria-hidden="true" /> : <ChevronRight size={14} aria-hidden="true" />}
                    <strong>{group.name}</strong>
                    {group.origin === 'idp' && <span className="group-badge">from provider</span>}
                  </button>
                  <span className="group-summary">
                    {group.member_ids.length} {group.member_ids.length === 1 ? 'member' : 'members'}
                    {' / '}
                    {group.atoms.length} {group.atoms.length === 1 ? 'permission' : 'permissions'}
                  </span>
                  {!showCreate && editingId === null && (
                    <span className="key-actions">
                      <button type="button" className="secondary-button compact" onClick={() => beginEdit(group)}>
                        Edit
                      </button>
                      <button type="button" className="secondary-button compact danger" onClick={() => deleteGroup(group)}>
                        <Trash2 size={13} /> Delete
                      </button>
                    </span>
                  )}
                </div>
                {isEditing ? (
                  <form className="inline-form settings-form" onSubmit={event => { event.preventDefault(); saveEdit(group) }}>
                    <div className="field">
                      <label className="field-label" htmlFor={`group-name-${group.id}`}>Name</label>
                      <input
                        id={`group-name-${group.id}`}
                        value={editName}
                        onChange={(event) => setEditName(event.target.value)}
                        maxLength={60}
                      />
                    </div>
                    <div className="field">
                      <label className="field-label" htmlFor={`group-desc-${group.id}`}>Description</label>
                      <input
                        id={`group-desc-${group.id}`}
                        value={editDescription}
                        onChange={(event) => setEditDescription(event.target.value)}
                        maxLength={500}
                      />
                    </div>
                    {permissionPicker(editPicked, setEditPicked)}
                    <div className="form-actions">
                      <button className="secondary-button" disabled={busy || !editName.trim()}>
                        {busy ? <LoaderCircle size={13} className="spin" /> : <Check size={13} />} Save changes
                      </button>
                      <button type="button" className="secondary-button" disabled={busy} onClick={() => setEditingId(null)}>Cancel</button>
                    </div>
                  </form>
                ) : (
                  <>
                    {group.description && <p className="group-description">{group.description}</p>}
                    <div className="scopes">
                      {group.atoms.map((atom) => (
                        <span key={atom} className="scope-chip" title={atom}>{permissionLabel(atom)}</span>
                      ))}
                      {group.atoms.length === 0 && <span className="empty-compact">No extra permissions</span>}
                    </div>
                  </>
                )}
                {isOpen && (
                  <div className="group-members">
                    <div className="group-members-head">
                      <Users size={14} aria-hidden="true" />
                      Members
                      {group.origin === 'idp' && (
                        <span className="group-member-note">Managed by the identity provider</span>
                      )}
                    </div>
                    <div className="member-chips">
                      {group.members.map((member) => (
                        <span key={member.id} className="member-chip">
                          @{member.username}
                          {group.origin === 'local' && (
                            <button type="button" aria-label={`Remove @${member.username}`} onClick={() => removeMember(group, member.id)}>
                              <X size={12} aria-hidden="true" />
                            </button>
                          )}
                        </span>
                      ))}
                      {group.members.length === 0 && <span className="empty-compact">No members yet.</span>}
                    </div>
                    {group.origin === 'local' && (
                      <div className="inline-form two-col">
                        <select
                          aria-label="Add member"
                          value=""
                          onChange={(event) => addMember(group, event.target.value)}
                        >
                          <option value="">Add member…</option>
                          {users
                            .filter((candidate) => !group.member_ids.includes(candidate.id))
                            .map((candidate) => (
                              <option key={candidate.id} value={candidate.id}>
                                @{candidate.username} ({candidate.role})
                              </option>
                            ))}
                        </select>
                      </div>
                    )}
                  </div>
                )}
              </div>
            )
          })}
          {!showCreate && groups.length === 0 && (
            <div className="empty-compact">No access groups yet.</div>
          )}
        </>
      )}
    </div>
  )
}
