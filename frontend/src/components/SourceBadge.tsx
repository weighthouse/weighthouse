// The source badge: one small neutral pill naming where a copy or a
// catalog entry came from. Always present on mixed rows; in dense
// pickers the initials keep it to a glyph.

const PROVIDER_TONES: Record<string, string> = {
  huggingface: 'huggingface',
  modelscope: 'modelscope',
  'user-upload': 'upload',
}

const PROVIDER_TITLES: Record<string, string> = {
  huggingface: 'Hugging Face',
  modelscope: 'ModelScope',
  'user-upload': 'User upload',
}

const INITIALS: Record<string, string> = {
  huggingface: 'HF',
  modelscope: 'MS',
  'user-upload': 'UP',
}

export function SourceBadge({
  source,
  initials = false,
}: {
  source?: string | null
  initials?: boolean
}) {
  const id = source || 'huggingface'
  const label = initials ? INITIALS[id] ?? id.slice(0, 2).toUpperCase() : PROVIDER_TITLES[id] ?? id
  const tone = PROVIDER_TONES[id] ?? 'neutral'
  return (
    <span className={`source-pill ${tone}`} title={`${PROVIDER_TITLES[id] ?? id} source`}>
      {label}
    </span>
  )
}
