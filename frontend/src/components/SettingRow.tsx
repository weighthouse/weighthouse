import type { ReactNode } from 'react'

export function SettingRow({
  k,
  v,
  act,
}: {
  k: ReactNode
  v: ReactNode
  act?: ReactNode
}) {
  return (
    <div className="sr">
      <span className="k">{k}</span>
      <span className="v">{v}</span>
      <span className="act">{act}</span>
    </div>
  )
}
