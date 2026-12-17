import { useState } from 'react'
import { X } from 'lucide-react'
import { api } from '../api'
import {
  densityOf, familiesOf, savedGroupsOf, savedViewsOf, withDensity, withFamilies,
  withoutGroup, withoutView, type UserPreferences,
} from '../libraryQuery.ts'
import { SettingRow } from './SettingRow'

export function Preferences({
  initial, onToast,
}: {
  initial: UserPreferences
  onToast: (message: string, tone: 'error') => void
}) {
  const [preferences, setPreferences] = useState(initial)
  const [saving, setSaving] = useState(false)
  const density = densityOf(preferences)
  const families = familiesOf(preferences)
  const views = savedViewsOf(preferences)
  const groups = savedGroupsOf(preferences)

  async function persist(next: UserPreferences, failure: string) {
    if (saving) return
    setSaving(true)
    setPreferences(next)
    try {
      const stored = await api.savePreferences(next)
      setPreferences(stored.preferences)
    } catch {
      setPreferences(preferences)
      onToast(failure, 'error')
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <div className="settings-section" id="prefs">
        <div className="s-head">
          <h2>Library display</h2>
        </div>
        <div className="settings-rows">
          <SettingRow
            k="Default view"
            v={
              <span className="density-toggle" role="group" aria-label="Display density">
                <button
                  type="button"
                  disabled={saving}
                  className={density === 'cards' ? 'on' : ''}
                  aria-pressed={density === 'cards'}
                  onClick={() => persist(withDensity(preferences, 'cards'), 'Could not save the display preference.')}
                >
                  Cards
                </button>
                <button
                  type="button"
                  disabled={saving}
                  className={density === 'rows' ? 'on' : ''}
                  aria-pressed={density === 'rows'}
                  onClick={() => persist(withDensity(preferences, 'rows'), 'Could not save the display preference.')}
                >
                  Rows
                </button>
              </span>
            }
          />
          <SettingRow
            k="Group by publisher"
            v={
              <span className="density-toggle" role="group" aria-label="Publisher families">
                <button
                  type="button"
                  disabled={saving}
                  className={!families ? 'on' : ''}
                  aria-pressed={!families}
                  onClick={() => persist(withFamilies(preferences, false), 'Could not save the display preference.')}
                >
                  Flat
                </button>
                <button
                  type="button"
                  disabled={saving}
                  className={families ? 'on' : ''}
                  aria-pressed={families}
                  onClick={() => persist(withFamilies(preferences, true), 'Could not save the display preference.')}
                >
                  Families
                </button>
              </span>
            }
          />
        </div>
      </div>

      <div className="settings-section" id="views">
        <div className="s-head">
          <h2>Saved views and model groups</h2>
        </div>
        {views.length === 0 && groups.length === 0 ? (
          <p className="s-desc">None saved yet. Save one from the Library toolbar.</p>
        ) : (
          <div className="settings-rows">
            {views.map((view) => (
              <SettingRow
                key={view.id}
                k={<>View / <strong>{view.name}</strong></>}
                v={<span className="mono">{view.query}</span>}
                act={
                  <button
                    type="button"
                    disabled={saving}
                    className="secondary-button compact danger"
                    onClick={() => {
                      if (!window.confirm(`Delete the view "${view.name}"?`)) return
                      persist(withoutView(preferences, view.id), 'Could not delete the view.')
                    }}
                  >
                    <X size={13} /> Remove
                  </button>
                }
              />
            ))}
            {groups.map((group) => (
              <SettingRow
                key={group.name}
                k={<>Model group / <strong>{group.name}</strong></>}
                v={
                  <span className="mono">
                    {group.repo_ids.length} model{group.repo_ids.length === 1 ? '' : 's'}
                  </span>
                }
                act={
                  <button
                    type="button"
                    disabled={saving}
                    className="secondary-button compact danger"
                    onClick={() => {
                      if (!window.confirm(`Delete the group "${group.name}"? The model copies stay in the library.`)) return
                      persist(withoutGroup(preferences, group.name), 'Could not delete the group.')
                    }}
                  >
                    <X size={13} /> Remove
                  </button>
                }
              />
            ))}
          </div>
        )}
      </div>
    </>
  )
}
