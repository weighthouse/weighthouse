import { BRAND } from './brand.ts'
import type {
  AgentKeyCreated,
  AgentKeyEvent,
  AgentKeyList,
  AuditEvent,
  AuthStatus,
  ServerStatus,
  Collection,
  DownloadJob,
  DownloadMode,
  Health,
  HubModel,
  HubModelDetails,
  LibraryFacets,
  LocalModel,
  LocalModelDetails,
  ModelNote,
  LocalCardSnapshot,
  MoveResult,
  OwnedRepository,
  SavedModel,
  StorageLocationInfo,
  User,
  VerifyReport,
  GroupRecord,
  WatchList,
  WatchRecord,
} from './types'
import type { UpdateDiff } from './updateDiff.ts'
import type { DeletionPlan } from './deletion.ts'

let csrfToken: string | null = null

function applyAuth(status: AuthStatus): AuthStatus {
  csrfToken = status.csrf_token
  return status
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers)
  if (init?.body && typeof init.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (csrfToken && init?.method && !['GET', 'HEAD'].includes(init.method)) {
    headers.set('X-CSRF-Token', csrfToken)
  }
  const response = await fetch(path, {
    credentials: 'same-origin',
    ...init,
    headers,
  })
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event(BRAND.unauthorizedEvent))
    throw new Error(payload.detail || `Request failed with status ${response.status}`)
  }
  return payload as T
}

const repoPath = (repoId: string) =>
  repoId
    .split('/')
    .map((part) => encodeURIComponent(part))
    .join('/')

export const api = {
  authStatus: () => request<AuthStatus>('/api/auth/status').then(applyAuth),
  setup: (payload: { username: string; display_name: string; password: string }) =>
    request<AuthStatus>('/api/auth/setup', {
      method: 'POST',
      body: JSON.stringify(payload),
    }).then(applyAuth),
  login: (payload: { username: string; password: string }) =>
    request<AuthStatus>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    }).then(applyAuth),
  logout: () =>
    request<{ status: string }>('/api/auth/logout', { method: 'POST' }).finally(() => {
      csrfToken = null
    }),
  users: () => request<{ items: User[] }>('/api/users'),
  meAtoms: () =>
    request<{ role: string; atoms: string[]; groups: { id: string; name: string }[] }>('/api/me/atoms'),
  atoms: () => request<{ items: string[] }>('/api/admin/atoms'),
  groups: () => request<{ items: GroupRecord[] }>('/api/admin/groups'),
  createGroup: (payload: { name: string; description: string; atoms: string[] }) =>
    request<GroupRecord>('/api/admin/groups', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateGroup: (id: string, payload: { name: string; description: string; atoms: string[] }) =>
    request<GroupRecord>(`/api/admin/groups/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  deleteGroup: (id: string) =>
    request(`/api/admin/groups/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  addGroupMember: (id: string, userId: string) =>
    request(`/api/admin/groups/${encodeURIComponent(id)}/members`, {
      method: 'POST',
      body: JSON.stringify({ user_id: userId }),
    }),
  removeGroupMember: (id: string, userId: string) =>
    request(`/api/admin/groups/${encodeURIComponent(id)}/members/${encodeURIComponent(userId)}`, {
      method: 'DELETE',
    }),
  groupsMinimal: () => request<{ items: { id: string; name: string; origin: 'local' | 'idp' }[] }>('/api/groups'),
  repoGrants: (repoId: string) =>
    request<{
      items: {
        principal_type: 'user' | 'group'
        principal_id: string
        principal_name: string
        atom: string
        granted_by: string | null
        created_at: string
      }[]
    }>(`/api/uploads/repositories/grants?repo_id=${encodeURIComponent(repoId)}`),
  setRepoGrants: (repoId: string, payload: { principal_type: 'user' | 'group'; principal_id: string; atoms: string[] }) =>
    request<{ added: number }>(`/api/uploads/repositories/grants?repo_id=${encodeURIComponent(repoId)}`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  revokeRepoGrant: (repoId: string, principalType: 'user' | 'group', principalId: string, atom: string) =>
    request(
      `/api/uploads/repositories/grants?repo_id=${encodeURIComponent(repoId)}&principal_type=${principalType}&principal_id=${encodeURIComponent(principalId)}&atom=${encodeURIComponent(atom)}`,
      { method: 'DELETE' },
    ),
  createUser: (payload: { username: string; display_name: string; password: string; role?: 'member' | 'viewer' }) =>
    request<User>('/api/users', { method: 'POST', body: JSON.stringify(payload) }),
  agentKeys: () => request<AgentKeyList>('/api/agent-keys'),
  createAgentKey: (payload: { name: string; scopes: string[]; user_id?: string }) =>
    request<AgentKeyCreated>('/api/agent-keys', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  revokeAgentKey: (keyId: string) =>
    request<{ status: string }>(`/api/agent-keys/${encodeURIComponent(keyId)}`, {
      method: 'DELETE',
    }),
  deleteAgentKey: (keyId: string) =>
    request<{ status: string }>(`/api/agent-keys/${encodeURIComponent(keyId)}/purge`, {
      method: 'DELETE',
    }),
  agentKeyEvents: (keyId: string) =>
    request<{ items: AgentKeyEvent[] }>(
      `/api/agent-keys/${encodeURIComponent(keyId)}/events`,
    ),
  watches: () => request<WatchList>('/api/watches'),
  checkWatchNow: () =>
    request<{ checked: number; unreachable: number }>('/api/watches/check', { method: 'POST' }),
  watchModel: (repoId: string, source?: string) =>
    request<WatchRecord>('/api/watches', {
      method: 'POST',
      body: JSON.stringify(source ? { repo_id: repoId, source } : { repo_id: repoId }),
    }),
  unwatchModel: (repoId: string, source?: string) =>
    request<{ status: string }>(
      `/api/watches/${repoPath(repoId)}${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'DELETE',
      },
    ),
  markWatchSeen: (repoId: string, source?: string) =>
    request<WatchRecord>(
      `/api/watches/${repoPath(repoId)}/seen${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'POST',
      },
    ),
  changePassword: (payload: { current_password: string; new_password: string }) =>
    request<{ status: string }>('/api/account/password', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  serverStatus: () => request<ServerStatus>('/api/admin/status'),
  auditEvents: () => request<{ items: AuditEvent[] }>('/api/admin/audit-events?limit=25'),
  health: () => request<Health>('/api/health'),
  searchModels: (params: URLSearchParams) =>
    request<{ items: HubModel[]; count: number }>(`/api/hub/models?${params.toString()}`),
  modelDetails: (repoId: string, source?: string) =>
    request<HubModelDetails>(
      `/api/hub/models/${repoPath(repoId)}${source ? `?source=${encodeURIComponent(source)}` : ''}`,
    ),
  downloads: () => request<{ items: DownloadJob[]; active: number }>('/api/downloads'),
  startDownload: (payload: {
    repo_id: string
    revision?: string
    mode?: DownloadMode
    gguf_path?: string
    exclude_unsafe?: boolean
    include_patterns?: string[]
    exclude_patterns?: string[]
    watch?: boolean
    source?: string
  }) =>
    request<DownloadJob>('/api/downloads', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  cancelDownload: (downloadId: string) =>
    request<DownloadJob>(`/api/downloads/${encodeURIComponent(downloadId)}/cancel`, {
      method: 'POST',
    }),
  pauseDownload: (downloadId: string) =>
    request<DownloadJob>(`/api/downloads/${encodeURIComponent(downloadId)}/pause`, {
      method: 'POST',
    }),
  resumeDownload: (downloadId: string) =>
    request<DownloadJob>(`/api/downloads/${encodeURIComponent(downloadId)}/resume`, {
      method: 'POST',
    }),
  pauseAllDownloads: () =>
    request<{ paused: DownloadJob[] }>('/api/downloads/pause-all', { method: 'POST' }),
  resumeAllDownloads: () =>
    request<{ resumed: DownloadJob[] }>('/api/downloads/resume-all', { method: 'POST' }),
  restartDownload: (downloadId: string) =>
    request<DownloadJob>(`/api/downloads/${encodeURIComponent(downloadId)}/restart`, {
      method: 'POST',
    }),
  moveDownloadToFront: (downloadId: string) =>
    request<DownloadJob>(`/api/downloads/${encodeURIComponent(downloadId)}/move-to-front`, {
      method: 'POST',
    }),
  deleteDownload: (downloadId: string) =>
    request<{ deleted: boolean }>(`/api/downloads/${encodeURIComponent(downloadId)}`, {
      method: 'DELETE',
    }),
  clearDownloads: (ids: string[]) =>
    request<{ deleted: number }>('/api/downloads/clear', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),
  localModels: (query = '', params: URLSearchParams = new URLSearchParams()) => {
    if (query) params.set('query', query)
    return request<{
      items: LocalModel[]
      count: number
      total_bytes: number
      facets?: LibraryFacets
    }>(`/api/local-models?${params.toString()}`)
  },
  preferences: () =>
    request<{ preferences: Record<string, unknown> }>('/api/preferences'),
  savePreferences: (preferences: Record<string, unknown>) =>
    request<{ preferences: Record<string, unknown> }>('/api/preferences', {
      method: 'PUT',
      body: JSON.stringify({ preferences }),
    }),
  modelNotes: (repoId: string, source?: string) =>
    request<{ items: ModelNote[]; count: number }>(
      `/api/local-models/${repoPath(repoId)}/notes${source ? `?source=${encodeURIComponent(source)}` : ''}`,
    ),
  localModelCard: (repoId: string, source?: string) =>
    request<LocalCardSnapshot>(
      `/api/local-models/${repoPath(repoId)}/card${source ? `?source=${encodeURIComponent(source)}` : ''}`,
    ),
  createModelNote: (repoId: string, body: string, source?: string) =>
    request<ModelNote>(
      `/api/local-models/${repoPath(repoId)}/notes${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'POST',
        body: JSON.stringify({ body }),
      },
    ),
  editModelNote: (repoId: string, noteId: string, body: string, source?: string) =>
    request<ModelNote>(
      `/api/local-models/${repoPath(repoId)}/notes/${encodeURIComponent(noteId)}${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'PATCH',
        body: JSON.stringify({ body }),
      },
    ),
  pinModelNote: (repoId: string, noteId: string, pinned: boolean, source?: string) =>
    request<ModelNote>(
      `/api/local-models/${repoPath(repoId)}/notes/${encodeURIComponent(noteId)}/pin${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'POST',
        body: JSON.stringify({ pinned }),
      },
    ),
  shareModelNotes: (repoId: string, noteId: string, shared: boolean, source?: string) =>
    request<{ items: ModelNote[] }>(
      `/api/local-models/${repoPath(repoId)}/notes/${encodeURIComponent(noteId)}/share${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      { method: 'POST', body: JSON.stringify({ shared }) },
    ),
  deleteModelNote: (repoId: string, noteId: string, source?: string) =>
    request<{ status: string }>(
      `/api/local-models/${repoPath(repoId)}/notes/${encodeURIComponent(noteId)}${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      { method: 'DELETE' },
    ),
  scanLocalModels: () =>
    request<{ count: number; models: LocalModel[]; scanned_at: string }>(
      '/api/local-models/scan',
      { method: 'POST' },
    ),
  localModelDetails: (repoId: string, source?: string) =>
    request<LocalModelDetails>(
      `/api/local-models/${repoPath(repoId)}${source ? `?source=${encodeURIComponent(source)}` : ''}`,
    ),
  localModelUpdates: (repoId: string, source?: string) =>
    request<UpdateDiff>(
      `/api/local-models/${repoPath(repoId)}/updates${source ? `?source=${encodeURIComponent(source)}` : ''}`,
    ),
  applyLocalModelUpdates: (repoId: string, paths: string[], source?: string) =>
    request<DownloadJob>(
      `/api/local-models/${repoPath(repoId)}/updates/apply${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'POST',
        body: JSON.stringify({ paths }),
      },
    ),
  localModelDeletionPlan: (repoId: string, source?: string) =>
    request<DeletionPlan>(
      `/api/local-models/${repoPath(repoId)}/deletion${source ? `?source=${encodeURIComponent(source)}` : ''}`,
    ),
  deleteLocalModelFiles: (repoId: string, paths: string[], source?: string) =>
    request<{ deleted: string[]; freed_bytes: number }>(
      `/api/local-models/${repoPath(repoId)}/deletion/files${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      { method: 'POST', body: JSON.stringify({ paths }) },
    ),
  deleteLocalModel: (repoId: string, confirmation: string, source?: string) =>
    request<{ status: string }>(
      `/api/local-models/${repoPath(repoId)}${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'DELETE',
        body: JSON.stringify({ confirmation }),
      },
    ),
  restoreLocalModel: (repoId: string, source?: string) =>
    request<LocalModelDetails>(
      `/api/local-models/${repoPath(repoId)}/restore${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'POST',
      },
    ),
  evictLocalModelCache: (repoId: string, source?: string) =>
    request<{ status: string; model: LocalModel }>(
      `/api/local-models/${repoPath(repoId)}/cache${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      { method: 'DELETE' },
    ),
  locations: () =>
    request<{ items: StorageLocationInfo[]; primary: string; count: number }>('/api/locations'),
  moveLocalModel: (repoId: string, destination: string, source?: string) =>
    request<MoveResult>(
      `/api/local-models/${repoPath(repoId)}/moves${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'POST',
        body: JSON.stringify({ destination }),
      },
    ),
  verifyLocalModel: (repoId: string, source?: string) =>
    request<VerifyReport>(
      `/api/local-models/${repoPath(repoId)}/verify${source ? `?source=${encodeURIComponent(source)}` : ''}`,
    ),
  collections: () => request<{ items: Collection[] }>('/api/collections'),
  createCollection: (payload: { name: string; description?: string }) =>
    request<Collection>('/api/collections', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteCollection: (collectionId: string) =>
    request<{ status: string }>(`/api/collections/${encodeURIComponent(collectionId)}`, {
      method: 'DELETE',
    }),
  savedModels: (query = '', collectionId = '') => {
    const params = new URLSearchParams()
    if (query) params.set('query', query)
    if (collectionId) params.set('collection_id', collectionId)
    return request<{ items: SavedModel[]; count: number }>(
      `/api/saved-models?${params.toString()}`,
    )
  },
  saveModel: (payload: {
    repo_id: string
    source: string | undefined
    note?: string
    collection_ids?: string[]
    metadata?: Record<string, unknown>
  }) =>
    request<SavedModel>('/api/saved-models', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  unsaveModel: (repoId: string, source?: string) =>
    request<{ status: string }>(
      `/api/saved-models/${repoPath(repoId)}${source ? `?source=${encodeURIComponent(source)}` : ''}`,
      {
        method: 'DELETE',
      },
    ),
  uploadRepositories: () =>
    request<{ items: OwnedRepository[] }>('/api/uploads/repositories'),
  createUploadRepository: (payload: {
    slug: string
    description?: string
    visibility?: 'private' | 'shared'
  }) =>
    request<OwnedRepository>('/api/uploads/repositories', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateUploadRepository: (
    repoId: string,
    payload: { description: string; visibility: 'private' | 'shared' },
  ) =>
    request<OwnedRepository>(
      `/api/uploads/repositories?repo_id=${encodeURIComponent(repoId)}`,
      { method: 'PATCH', body: JSON.stringify(payload) },
    ),
  finalizeUploadRepository: (repoId: string) =>
    request<OwnedRepository>(
      `/api/uploads/repositories/finalize?repo_id=${encodeURIComponent(repoId)}`,
      { method: 'POST' },
    ),
  deleteUploadRepository: (repoId: string, confirmation: string) =>
    request<{ status: string }>(
      `/api/uploads/repositories?repo_id=${encodeURIComponent(repoId)}`,
      {
        method: 'DELETE',
        body: JSON.stringify({ confirmation }),
      },
    ),
  uploadFile: async (
    repoId: string,
    filePath: string,
    file: File,
    chunkBytes: number,
    onProgress: (uploaded: number) => void,
  ) => {
    const params = new URLSearchParams({ repo_id: repoId, path: filePath })
    const status = await request<{ offset: number; complete: boolean }>(
      `/api/uploads/repositories/files/status?${params.toString()}`,
    )
    if (status.complete && status.offset === file.size) {
      onProgress(file.size)
      return
    }
    if (status.complete || status.offset > file.size) {
      throw new Error(`A different completed or partial file already exists at ${filePath}.`)
    }
    let offset = status.offset
    do {
      const chunk = file.slice(offset, Math.min(file.size, offset + chunkBytes))
      const headers = new Headers({
        'Content-Type': 'application/octet-stream',
        'Upload-Offset': String(offset),
        'Upload-Length': String(file.size),
      })
      if (csrfToken) headers.set('X-CSRF-Token', csrfToken)
      const response = await fetch(
        `/api/uploads/repositories/files?${params.toString()}`,
        {
          method: 'PUT',
          credentials: 'same-origin',
          headers,
          body: chunk,
        },
      )
      const result = await response.json().catch(() => ({}))
      if (!response.ok) {
        throw new Error(result.detail || `Upload failed with status ${response.status}`)
      }
      offset = result.offset
      onProgress(offset)
      if (file.size === 0) break
    } while (offset < file.size)
  },
}
