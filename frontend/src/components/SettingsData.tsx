import { useEffect, useState, type ReactNode } from 'react'

// Mount with the active panel. Ignore responses that arrive after navigation.
export function SettingsData<T>({
  load, children,
}: {
  load: () => Promise<T>
  children: (value: T, refresh: () => void) => ReactNode
}) {
  const [revision, setRevision] = useState(0)
  const [data, setData] = useState<T>()
  const [failed, setFailed] = useState(false)

  function refresh() {
    setFailed(false)
    setData(undefined)
    setRevision(value => value + 1)
  }

  useEffect(() => {
    let active = true
    load()
      .then(result => { if (active) setData(result) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [load, revision])

  if (failed) return (
    <div className="s-head" role="alert">
      <p>Could not load these settings.</p>
      <button className="secondary-button compact" onClick={refresh}>Try again</button>
    </div>
  )
  if (data === undefined) return <p className="s-desc" role="status">Loading…</p>
  return children(data, refresh)
}
