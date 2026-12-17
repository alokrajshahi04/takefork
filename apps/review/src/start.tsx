import { useRef, useState, type ReactNode } from 'react'
import {
  ArrowRight,
  ArrowUpRight,
  Check,
  Film,
  FileVideo,
  HardDrive,
  LockKeyhole,
  Pause,
  Play,
  Plus,
  RotateCcw,
  ScanLine,
  Trash2,
  Upload,
  X,
} from 'lucide-react'
import {
  api,
  clock,
  endpoint,
  human,
  rangeText,
  safeMessage,
  size,
  timeRange,
  thumb,
  type Job,
  type Plan,
  type Review,
  type Session,
  type Span,
  type StartJob,
} from './model'
import { Banner, Meta, Modal, Seconds } from './components'

type HomeProps = {
  info: Session
  open: (id: string) => void
  file: (file: File) => void
  trySample: () => void
  privacy: () => void
  remove: (id: string, title: string) => void
  busy: boolean
}
export function Home({ info, open, file, trySample, privacy, remove, busy }: HomeProps) {
  const [over, hover] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  return (
    <main className="home">
      <div className="welcome">
        <section className="welcome-copy">
          <div className="kicker">
            <span className="signal" /> Recording → clips
          </div>
          <h1>
            Cut the good take.<br />
            <em>Keep the evidence.</em>
          </h1>
          <p>
            Line up retries from one recording. Export the clean take and a separate clip of what went
            wrong.
          </p>
          <ol className="import-steps">
            <li><b>01</b> Open your recording</li>
            <li><b>02</b> Set in and out while you watch</li>
            <li><b>03</b> Export each clip or compare two takes</li>
          </ol>
          <button disabled={busy} className="link" onClick={trySample}>
            <Play fill="currentColor" /> Explore a sample instead
          </button>
        </section>
        <section
          className={'drop ' + (over ? 'over' : '')}
          onDragOver={(e) => {
            e.preventDefault()
            hover(true)
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node)) hover(false)
          }}
          onDrop={(e) => {
            e.preventDefault()
            hover(false)
            if (!busy && e.dataTransfer.files[0]) file(e.dataTransfer.files[0])
          }}
        >
          <svg className="drop-art" viewBox="0 0 240 100" aria-hidden="true">
            <path d="M20 50H76Q97 50 111 33T151 16H218" stroke="#176247" />
            <path d="M76 50Q97 50 111 67T151 84H218" stroke="#bd3626" />
            <path d="M20 50H76" stroke="#191A18" />
            <rect x="8" y="39" width="22" height="22" rx="5" fill="#191a18" />
            <path d="m16 45 8 5-8 5Z" fill="#fff" />
            <circle cx="217" cy="16" r="11" fill="#176247" />
            <path d="m212 16 3 3 6-6" stroke="white" />
            <circle cx="217" cy="84" r="11" fill="#bd3626" />
            <path d="m213 80 8 8m0-8-8 8" stroke="white" />
          </svg>
          <h2>{over ? 'Drop to open' : 'Drop a recording here'}</h2>
          <p>MP4 or WebM · Up to 15 minutes and 2 GiB</p>
          <input
            ref={input}
            type="file"
            accept="video/mp4,video/webm,.mp4,.webm"
            hidden
            onChange={(e) => {
              if (e.target.files?.[0]) file(e.target.files[0])
              e.target.value = ''
            }}
          />
          <button onClick={() => input.current?.click()} disabled={busy} className="primary">
            <Upload /> Open a recording
          </button>
          <span className="note">
            <LockKeyhole /> Manual editing stays on this device
          </span>
        </section>
      </div>
      <div className="home-privacy">
        <span>
          <HardDrive />
          Silent clips in this version. Originals stay untouched.
        </span>
        <button className="link" onClick={privacy}>
          How your data is handled <ArrowUpRight />
        </button>
      </div>
      {info.projects.length > 0 && (
        <section className="recent">
          <h2>On this device</h2>
          <ul>
            {info.projects.map((p) => (
              <li key={p.id}>
                <button className="open-project" onClick={() => open(p.id)} disabled={busy}>
                  <FileVideo />
                  <span>{p.title || 'Untitled recording'}</span>
                  <small>{p.origin === 'sample_hand_labeled' ? 'Sample replay' : human(p.origin)}</small>
                  <ArrowRight />
                </button>
                <button
                  className="icon-btn"
                  disabled={busy}
                  onClick={() => remove(p.id, p.title)}
                  aria-label={'Delete ' + p.title}
                  title="Delete managed project"
                >
                  <Trash2 />
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </main>
  )
}

type SetupProps = {
  review: Review
  info: Session
  showReview: (review: Review) => void
  onJob: (id: string) => void
  trySample: () => void
  span?: Span
  busy: boolean
  back: () => void
}
export function Setup({ review: r, info, showReview, onJob, trySample, span, busy, back }: SetupProps) {
  const [task, setTask] = useState(r.task || '')
  const [success, setSuccess] = useState(r.success || '')
  const [cap, setCap] = useState(60)
  const [ranges, setRanges] = useState<Span[]>(
    span ? [span] : r.included?.length ? r.included : [[0, r.duration_ms]]
  )
  const [plan, setPlan] = useState<Plan | null>(null)
  const [error, setError] = useState('')
  const [working, setWorking] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [startFrame, setStartFrame] = useState(0)
  const pageSize = 6
  const shown = plan?.frames.slice(startFrame, startFrame + pageSize) || []
  const [frameError, setFrameError] = useState(false)
  const [hasTypedKey, setHasTypedKey] = useState(false)
  const [fullFrame, setFullFrame] = useState<number | null>(null)
  const secret = useRef<HTMLInputElement>(null)
  const root = endpoint(r.id)
  const validate = (manual: boolean) => {
    if (!manual && (!Number.isInteger(cap) || cap < 1 || cap > 60)) return 'The maximum request count is 1 to 60.'
    if (
      ranges.some(
        ([a, b], i) =>
          !Number.isInteger(a) ||
          !Number.isInteger(b) ||
          a < 0 ||
          b <= a ||
          b > r.duration_ms ||
          (i > 0 && a < ranges[i - 1][1])
      )
    )
      return 'Use ordered, non-overlapping ranges within the recording. End times must come after start times.'
    return ''
  }
  async function preview(manual = false) {
    if (manual && r.origin === 'live') {
      showReview(r)
      return
    }
    const message = validate(manual)
    if (message) {
      setError(message)
      return
    }
    if (!manual && (!task.trim() || !success.trim())) {
      setError('Describe the task and the visible success cue.')
      return
    }
    setError('')
    setWorking(manual ? 'Applying local scope…' : 'Sampling locally…')
    try {
      if (manual) {
        setPlan(null)
        setConfirm(false)
        const result = await api<Review>(root + '/review', 'PATCH', {
          revision: r.revision,
          edit: {
            op: 'scope',
            included: ranges,
            task: task.trim() || 'Manual review',
            success: success.trim(),
          },
        })
        showReview(result)
      } else {
        const result = await api<Plan>(root + '/plan', 'POST', {
          task: task.trim(),
          success: success.trim(),
          included: ranges,
          max_requests: cap,
        })
        setPlan(result)
        setConfirm(false)
        setStartFrame(0)
        setFrameError(false)
        setHasTypedKey(false)
        window.scrollTo(0, 0)
      }
    } catch (e) {
      setError(safeMessage(e))
    } finally {
      setWorking('')
    }
  }
  async function analyse() {
    if (!confirm || !plan || working) return
    const key = secret.current?.value.trim()
    if (!key && !info.has_key) {
      setError('Set GEMINI_API_KEY before launch or enter a key in the masked field.')
      return
    }
    setWorking('Starting approved plan…')
    setError('')
    if (secret.current) secret.current.value = ''
    setHasTypedKey(false)
    try {
      const { job_id } = await api<StartJob>(root + '/jobs', 'POST', {
        plan_hash: plan.plan_hash,
        approved: true,
        ...(key ? { api_key: key } : {}),
      })
      onJob(job_id)
    } catch (e) {
      setError(safeMessage(e))
      setConfirm(false)
    } finally {
      setWorking('')
    }
  }
  const locked = !!working || busy
  return (
    <main className="setup">
      <button
        className="link"
        disabled={locked}
        onClick={() => {
          setError('')
          if (plan) {
            setPlan(null)
            setConfirm(false)
          } else back()
        }}
      >
        ← {plan ? 'Edit selection' : 'Back'}
      </button>
      <div className="page-title">
        <span className="kicker">Local recording / {plan ? '02' : '01'}</span>
        <h1>{plan ? 'Review what leaves your device.' : 'Set up a manual review.'}</h1>
      </div>
      <div className="setup-grid">
        <aside>
          <img
            className="thumbnail"
            alt="Local preview of the recording"
            src={r.thumbnail_url || thumb(r, 0)}
          />
          <h3>{r.title || 'Recording'}</h3>
          <Meta review={r} />
          <p className="fine">
            {r.probe.has_audio ? 'Audio detected and excluded' : 'No audio detected'} ·{' '}
            {size(r.probe.available_bytes || info.available_bytes)} free
          </p>
          <div className="divided small">
            <strong>
              <LockKeyhole /> Original stays local
            </strong>
            <p>
              Manual review and exports work without a key. Only approved analysis sends selected images
              and text to Google.
            </p>
            <button className="link" disabled={locked} onClick={trySample}>
              Try the offline sample <ArrowRight />
            </button>
          </div>
        </aside>
        {!plan ? (
          <form
            onSubmit={(e) => {
              e.preventDefault()
              void preview()
            }}
            noValidate
          >
            <label className="field">
              Task <span className="muted fine">Optional for manual review</span>
              <input
                value={task}
                maxLength={400}
                placeholder="Join the waitlist"
                onChange={(e) => setTask(e.target.value)}
              />
            </label>
            <label className="field">
              What does success look like? <span className="muted fine">Optional for manual review</span>
              <input
                maxLength={400}
                placeholder="A confirmation says I joined."
                value={success}
                onChange={(e) => setSuccess(e.target.value)}
              />
            </label>
            <div className="divided">
              <h3>Footage to include</h3>
              {span && (
                <Banner>
                  This narrows the project’s scope. Only this selection will be included in the new
                  review. Keep other ranges by including them below.
                </Banner>
              )}
              <p className="small">
                Set the approximate start below. To skip sensitive footage, include only the parts before
                and after it. Gaps are excluded from matching, analysis and export.
              </p>
              {ranges.map(([a, b], i) => (
                <div className="interval" key={i}>
                  <Seconds
                    id={'start-' + i}
                    label="From"
                    value={a}
                    max={r.duration_ms}
                    onChange={(ms) => setRanges(ranges.map((s, j) => (i === j ? [ms, b] : s)))}
                  />
                  <Seconds
                    id={'end-' + i}
                    label="To"
                    value={b}
                    max={r.duration_ms}
                    onChange={(ms) => setRanges(ranges.map((s, j) => (i === j ? [a, ms] : s)))}
                  />
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={'Remove range ' + (i + 1)}
                    disabled={ranges.length === 1}
                    onClick={() => setRanges(ranges.filter((_, j) => j !== i))}
                  >
                    <Trash2 />
                  </button>
                </div>
              ))}
              <button
                type="button"
                className="link"
                disabled={ranges.length >= 24}
                onClick={() => {
                  const last = ranges[ranges.length - 1][1]
                  setRanges([...ranges, [Number.isFinite(last) ? last : 0, r.duration_ms]])
                }}
              >
                <Plus />
                Add included range
              </button>
            </div>
            <div className="manual-start">
              <div>
                <h3>Review on this device</h3>
                <p className="small">Mark the failed and successful takes yourself, then compare and export them. No key or upload.</p>
              </div>
              <button
                className="primary"
                type="button"
                disabled={locked}
                onClick={() => void preview(true)}
              >
                {r.origin === 'live' ? 'Return to review' : 'Review without Gemini'} <ArrowRight />
              </button>
            </div>
            {error && <div role="alert"><Banner error>{error}</Banner></div>}
            {working && <div role="status"><Banner>{working}</Banner></div>}
            <details className="optional-analysis">
              <summary>Optional model-assisted plan</summary>
              <p className="small">Preview selected frames locally before deciding whether to send them to Google. A task and success cue are required for this path.</p>
              <label className="field cap">
                Maximum requests, including retries
                <input
                  type="number"
                  min={1}
                  max={60}
                  step={1}
                  defaultValue={cap}
                  onChange={(e) => setCap(e.target.valueAsNumber)}
                />
              </label>
              <button className="secondary" type="submit" disabled={locked}>
                <ScanLine />
                Preview local plan
              </button>
            </details>
          </form>
        ) : (
          <section>
            <div className="facts">
              <div>
                <strong>{plan.frames.length}</strong>images in plan
              </div>
              <div>
                <strong>{plan.planned_requests}</strong>planned requests
              </div>
              <div>
                <strong>{plan.max_requests}</strong>hard limit
              </div>
            </div>
            <p className="small">
              Includes {plan.refinements ?? 0} optional refinement frames. Up to{' '}
              {plan.refinement_reserve} extra requests are reserved for a closer look. Retries count
              toward the limit.
            </p>
            {!!plan.unscanned?.length && (
              <Banner>
                Not covered by the plan: {plan.unscanned.map(timeRange).join(', ')}. Shorten the
                selection or adjust the budget.
              </Banner>
            )}
            <div className="divided">
              <h3>Selected frames</h3>
              <p className="small">
                Included: {plan.included.map(timeRange).join(', ')}. Open a frame to inspect it.
              </p>
              <div className="frame-grid">
                {shown.map((f, i) => (
                  <button
                    key={f.url}
                    type="button"
                    onClick={() => setFullFrame(startFrame + i)}
                    title={f.reasons?.join(', ')}
                  >
                    <img
                      src={f.url}
                      onError={() => setFrameError(true)}
                      alt={'Inspect frame at ' + clock(f.timestamp_ms, 3)}
                    />
                    <span>
                      {clock(f.timestamp_ms, 3)}
                      {f.refinement ? ' · refine' : ''}
                    </span>
                  </button>
                ))}
              </div>
              <div className="frame-pages">
                <button
                  type="button"
                  className="link"
                  disabled={startFrame === 0}
                  onClick={() => setStartFrame(startFrame - pageSize)}
                >
                  Previous frames
                </button>
                <span className="mono" role="status">
                  {startFrame + 1}–{startFrame + shown.length} / {plan.frames.length}
                </span>
                <button
                  type="button"
                  className="link"
                  disabled={startFrame + pageSize >= plan.frames.length}
                  onClick={() => setStartFrame(startFrame + pageSize)}
                >
                  Next frames
                </button>
              </div>
              {frameError && (
                <Banner error>Preview unavailable. Edit your selection and prepare a new plan.</Banner>
              )}
              {fullFrame !== null && (
                <Modal
                  wide
                  title={'Frame at ' + clock(plan.frames[fullFrame].timestamp_ms, 3)}
                  close={() => setFullFrame(null)}
                >
                  <img
                    className="large-frame"
                    alt="Selected outgoing frame"
                    src={plan.frames[fullFrame].url}
                  />
                  <div className="actions">
                    <button
                      className="secondary"
                      disabled={fullFrame === 0}
                      onClick={() => setFullFrame(fullFrame - 1)}
                    >
                      Previous
                    </button>
                    <button
                      className="secondary"
                      disabled={fullFrame + 1 === plan.frames.length}
                      onClick={() => setFullFrame(fullFrame + 1)}
                    >
                      Next
                    </button>
                  </div>
                </Modal>
              )}
            </div>
            <div className="divided">
              <h3>Data and billing</h3>
              <p>{plan.disclosure}</p>
              <p className="small">
                Model: <code>{plan.model}</code>.{' '}
                <a target="_blank" rel="noreferrer" href="https://ai.google.dev/gemini-api/terms">
                  Read Google’s terms <ArrowUpRight />
                </a>
              </p>
            </div>
            <div className="divided">
              <h3>Text sent with the images</h3>
              <p className="small">
                <b>Task:</b> {plan.task}
                <br />
                <b>Success:</b> {plan.success}
              </p>
              <details>
                <summary>Review {plan.checks.length} checks</summary>
                {plan.checks.map((id) => (
                  <p className="small" key={id}>
                    <b>{id}</b> {plan.detectors?.[id]}
                  </p>
                ))}
              </details>
            </div>
            <div className="divided">
              {info.has_key ? (
                <div className="key-source">
                  <Check />
                  Using GEMINI_API_KEY from the local process.
                </div>
              ) : (
                <label className="field">
                  Gemini API key · used in memory only
                  <input
                    ref={secret}
                    type="password"
                    autoComplete="off"
                    onInput={(e) => setHasTypedKey(!!e.currentTarget.value.trim())}
                    spellCheck={false}
                    maxLength={512}
                    placeholder="Paste key or set GEMINI_API_KEY"
                  />
                </label>
              )}
              <label className="check">
                <input
                  type="checkbox"
                  checked={confirm}
                  disabled={locked}
                  onChange={(e) => setConfirm(e.target.checked)}
                />
                <span>
                  I reviewed these images and approve sending this plan, up to {plan.max_requests}{' '}
                  requests.
                </span>
              </label>
              {error && <Banner error>{error}</Banner>}
              {working && <Banner>{working}</Banner>}
              <div className="actions">
                <button
                  disabled={!confirm || locked || frameError || (!info.has_key && !hasTypedKey)}
                  className="primary"
                  onClick={analyse}
                >
                  Analyse with Gemini <ArrowRight />
                </button>
                <button className="link" disabled={locked} onClick={() => void preview(true)}>
                  {r.origin === 'live' ? 'Return to review' : 'Review without Gemini'}
                </button>
              </div>
            </div>
          </section>
        )}
      </div>
    </main>
  )
}

export function JobPanel({
  job,
  control,
  secondary,
  showPartial,
}: {
  job: Job
  control: (action: string) => void
  secondary?: ReactNode
  showPartial?: () => void
}) {
  const completed = job.processed ?? 0,
    remaining = job.remaining ?? 0
  const usage = typeof job.usage === 'number' ? job.usage : (job.usage?.total_input_tokens ?? job.tokens)
  const calls =
    job.calls ?? job.requests ?? (typeof job.usage === 'object' ? job.usage?.requests : undefined)
  const skipped = job.skipped?.length ? job.skipped : job.unscanned
  const paused = job.status === 'paused'
  return (
    <section className="job-panel">
      <div className="job-heading">
        <h2>
          <Film />
          {human(job.stage) || 'Preparing analysis'}
        </h2>
        <span className="badge">{human(job.status)}</span>
      </div>
      {completed + remaining > 0 && (
        <progress value={completed} max={completed + remaining} aria-label="Completed windows" />
      )}
      <p className="mono" role="status">
        {job.processed === undefined
          ? 'Waiting for local job status'
          : completed + ' processed · ' + remaining + ' remaining'}
        {calls != null ? ' · ' + calls + ' requests' : ''}
      </p>
      <p className="small">{usage != null ? usage + ' input tokens' : 'Usage unavailable'}</p>
      {!!skipped?.length && (
        <details>
          <summary>Skipped footage</summary>
          <p>{skipped.map(rangeText).join(', ')}</p>
        </details>
      )}
      {!!job.observations?.length && (
        <details>
          <summary>Latest frame checks</summary>
          {job.observations.map((ob, i) => (
            <p key={i} className="small">
              <time>{clock(ob.timestamp_ms, 3)}</time>{' '}
              {Object.entries(ob.scores || {})
                .map(([name, v]) => human(name) + ': ' + (v == null ? 'unknown' : v.toFixed(2)))
                .join(' · ')}
            </p>
          ))}
        </details>
      )}
      {job.error && <Banner error>{job.error}</Banner>}
      <div className="actions">
        {!job.done && (
          <>
            <button
              className="secondary"
              disabled={job.status === 'pausing' || job.status === 'cancelling'}
              onClick={() => control(paused ? 'resume' : 'pause')}
            >
              {paused ? (
                <>
                  <RotateCcw />
                  Resume
                </>
              ) : (
                <>
                  <Pause />
                  Pause
                </>
              )}
            </button>
            <button
              className="secondary"
              disabled={job.status === 'cancelling'}
              onClick={() => control('cancel')}
            >
              <X />
              Cancel
            </button>
          </>
        )}
        {showPartial && (
          <button className="link" onClick={showPartial}>
            View partial results
          </button>
        )}
        {secondary}
      </div>
    </section>
  )
}
