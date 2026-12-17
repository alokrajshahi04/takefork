/** Wire contract. All editing boundaries are absolute source PTS, in milliseconds. */
export type Span = [number, number]
export type Decision = 'use_for_demo' | 'save_as_evidence' | 'needs_review' | 'ignore'
export type Attempt = {
  id: string
  start_ms: number
  end_ms: number
  anchor_ms: number | null
  outcome_ms: number | null
  outcome: 'success' | 'error' | 'unknown'
  decision?: Decision | null
  score?: number | null
  review_reason?: string | null
  scores?: Record<string, number | null>
  uncertainty_ms?: Span | null
  warning?: string
  marker_source?: string
  manual?: boolean
  evidence_label?: string
}
export type Pair = {
  left: string
  right: string
  offset_ms: number | null
  divergence_ms?: Span | null
  manual?: boolean
}
export type Clip = { file: string; source: string; range_ms: Span }
export type Item = { id: string; title: string; origin: string }
export type Session = {
  token: string
  project_id?: string | null
  has_key: boolean
  projects: Item[]
  available_bytes?: number
}
export type Review = Item & {
  project_id: string
  status: string
  media_url: string
  thumbnail_url: string
  probe: {
    width: number
    height: number
    fps?: number
    duration_ms: number
    codec: string
    has_audio: boolean
    available_bytes: number
    rotation?: number
  }
  duration_ms: number
  task: string
  success: string
  revision: number
  attempts: Attempt[]
  pair?: Pair | null
  outputs: Clip[]
  suggestions?: Pair[]
  edits?: unknown[]
  can_undo?: boolean
  included?: Span[]
  unscanned?: Span[]
  recommended_id?: string | null
  conflicts?: { reason: string }[]
  errors?: { message?: string }[]
  usage?: { total_input_tokens?: number | null; requests?: number; observed_input_tokens?: number }
  observations?: { timestamp_ms: number; scores: Record<string, number | null> }[]
}
export type Edit = {
  op: Decision | 'split' | 'merge' | 'move_anchor' | 'trim' | 'undo' | 'add' | 'pair' | 'unpair'
  id?: string
  at_ms?: number
  left?: string
  right?: string
  start_ms?: number
  end_ms?: number
  anchor_ms?: number
  decision?: 'use_for_demo' | 'save_as_evidence'
}
export type Plan = {
  plan_hash: string
  planned_requests: number
  refinement_reserve: number
  disclosure: string
  model: string
  max_requests: number
  refinements: number
  task: string
  success: string
  included: Span[]
  frames: { timestamp_ms: number; url: string; reasons?: string[]; refinement?: boolean }[]
  checks: string[]
  detectors?: Record<string, string>
  unscanned?: Span[]
}
export type Job = {
  seq?: number
  observations?: Review['observations']
  status: string
  stage: string
  processed?: number
  remaining?: number
  usage?: number | Record<string, number> | null
  unscanned?: Span[]
  error?: string
  notice?: string | null
  done: boolean
  files?: { file: string; url: string }[]
  requests?: number
  calls?: number
  tokens?: number | null
  skipped?: Span[]
}
export type StartJob = { job_id: string }
export const endpoint = (id: string) => '/v1/projects/' + encodeURIComponent(id)
export const thumb = (review: Review, ms: number) =>
  endpoint(review.id) +
  '/thumbnail?timestamp_ms=' +
  Math.max(0, Math.min(review.duration_ms - 1, Math.round(ms)))
export const sample = (review: Review) => review.origin === 'sample_hand_labeled'
export const rangeText = (span: Span) => clock(span[0]) + ' – ' + clock(span[1])
export const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(max, n))
export const sec = (n: number) => Number((n / 1000).toFixed(3))
export const human = (s?: string) => s?.replace(/_/g, ' ') || ''
export const size = (bytes?: number) =>
  !bytes || bytes < 0
    ? 'Unknown'
    : bytes > 1024 ** 3
      ? (bytes / 1024 ** 3).toFixed(1) + ' GiB'
      : Math.round(bytes / 1024 ** 2) + ' MiB'
export const clock = (ms: number, precision = 0) => {
  const n = Math.round(Math.abs(ms || 0))
  return (
    (ms < 0 ? '−' : '') +
    String(Math.floor(n / 60000)).padStart(2, '0') +
    ':' +
    String(Math.floor(n / 1000) % 60).padStart(2, '0') +
    (precision ? '.' + (n % 1000).toString().padStart(3, '0').slice(0, precision) : '')
  )
}
export const precise = (ms: number) => clock(ms, ms % 1000 === 0 ? 0 : 3)
export const timeRange = (s: Span) => precise(s[0]) + ' – ' + precise(s[1])
export const offsetText = (ms: number) => (ms < 0 ? '−' : '+') + (Math.abs(ms) / 1000).toFixed(2) + 's'
export const shortId = (id: string) => (id.startsWith('m-') ? id.slice(2, 6) : id).toUpperCase()
export const label = (attempt: Attempt) => 'Take ' + shortId(attempt.id)
export const outcome = (t: Attempt) =>
  t.decision === 'ignore'
    ? 'Ignored'
    : t.decision === 'needs_review'
      ? 'Needs review'
      : t.decision === 'save_as_evidence'
        ? 'Evidence'
        : t.decision === 'use_for_demo'
          ? 'Demo'
          : t.review_reason
            ? 'Needs review'
            : t.outcome === 'error'
              ? 'Failed'
              : t.outcome === 'success'
                ? 'Worked'
                : 'Needs review'
export const tone = (t: Attempt) =>
  ({
    Failed: 'danger',
    Worked: 'success',
    Demo: 'success',
    Evidence: 'danger',
    Ignored: 'quiet',
    'Needs review': 'amber',
  })[outcome(t)]
export const isDemo = (clip: Clip) => clip.file === 'demo.mp4'
export const safeMessage = (e: unknown) =>
  e instanceof Error ? e.message : 'Action failed. Please try again.'
let sessionToken = ''
export async function api<T>(path: string, method = 'GET', body?: object): Promise<T> {
  const headers: Record<string, string> = {}
  if (method !== 'GET') {
    if (body instanceof File) headers['X-TakeFork-Filename'] = encodeURIComponent(body.name.slice(0, 130))
    headers['X-TakeFork-Token'] = sessionToken
    headers['Content-Type'] =
      body instanceof File
        ? body.type === 'video/webm' || body.name.toLowerCase().endsWith('.webm')
          ? 'video/webm'
          : 'video/mp4'
        : 'application/json'
  }
  let response: Response
  try {
    response = await fetch(path, {
      headers,
      credentials: 'same-origin',
      mode: 'same-origin',
      method,
      cache: 'no-store',
      body: body instanceof File ? body : body ? JSON.stringify(body) : undefined,
    })
  } catch {
    throw new Error('Could not reach the local service. Make sure TakeFork is still running.')
  }
  const result = await response.json().catch(() => null)
  if (!response.ok || !result) {
    if (response.status === 409)
      throw new ConflictError(result?.error || 'This review has changed. Reload before editing.')
    throw new Error(result?.error || 'Could not complete this action. Try reopening the project.')
  }
  return result
}
export class ConflictError extends Error {}
export async function session() {
  const s = await api<Session>('/v1/session')
  sessionToken = s.token
  return s
}
export function spanGaps(duration: number, included: Span[]): Span[] {
  if (!included.length) return []
  const gaps: Span[] = []
  let prev = 0
  for (const [left, right] of included) {
    if (left > prev) gaps.push([prev, left])
    prev = right
  }
  if (prev < duration) gaps.push([prev, duration])
  return gaps
}
