import { useEffect, useState } from 'react'
import { Check, Download, FileText, Film, Play, Pause, RefreshCw } from 'lucide-react'
import { Modal, Seconds, Banner } from './components'
import {
  api,
  endpoint,
  shortId,
  isDemo,
  timeRange,
  precise,
  sec,
  clamp,
  label,
  safeMessage,
  outcome,
  clock,
  sample,
  type Span,
  type Review,
  type Attempt,
  type Edit,
  type Clip,
  type StartJob,
  type Job,
} from './model'

export type EditorKind = 'trim' | 'move_anchor' | 'split' | 'add' | 'pair' | 'merge'
type EditorProps = {
  kind: EditorKind
  attempt?: Attempt
  review: Review
  time: number
  close: () => void
  busy: boolean
  edit: (command: Edit) => Promise<Review>
  saved: (next: Review) => void
}
// Find free intervals without extending a take across an excluded area.
function available(review: Review, except?: string) {
  const spans = review.included?.length ? review.included : [[0, review.duration_ms] as Span]
  let free = [...spans]
  for (const t of review.attempts) {
    if (t.id === except) continue
    free = free.flatMap(([a, b]): Span[] => {
      if (t.end_ms <= a || t.start_ms >= b) return [[a, b]]
      const parts: Span[] = []
      if (t.start_ms > a) parts.push([a, t.start_ms])
      if (t.end_ms < b) parts.push([t.end_ms, b])
      return parts
    })
  }
  return free
}
export function EditDialog({
  kind,
  attempt: t,
  review: r,
  time,
  close,
  busy,
  edit,
  saved,
}: EditorProps) {
  const free = available(r, kind === 'trim' ? t?.id : undefined)
  const first = free.find(([a, b]) => a <= time && b > time) || free[0]
  const [zone, setZone] = useState<Span | undefined>(
    kind === 'trim' ? free.find(([a, b]) => t && t.start_ms >= a && t.end_ms <= b) : first
  )
  const [start, setStart] = useState(kind === 'trim' ? t!.start_ms : (zone?.[0] ?? 0))
  const [end, setEnd] = useState(kind === 'trim' ? t!.end_ms : (zone?.[1] ?? r.duration_ms))
  const [at, setAt] = useState(
    kind === 'move_anchor'
      ? (t?.anchor_ms ?? time)
      : kind === 'split' && t
        ? time <= t.start_ms || time >= t.end_ms
          ? Math.round((t.start_ms + t.end_ms) / 2)
          : time
        : time
  )
  const [withMarker, setWithMarker] = useState(false)
  const linked = r.attempts.filter((t) => t.anchor_ms != null)
  const [left, setLeft] = useState(r.pair?.left ?? linked[0]?.id ?? '')
  const [right, setRight] = useState(r.pair?.right ?? linked[1]?.id ?? '')
  const [error, setError] = useState('')
  const markerMin = kind === 'add' ? start : t!.start_ms + (kind === 'split' ? 1 : 0)
  const markerMax = (kind === 'add' ? end : t!.end_ms) - 1
  const next = t ? r.attempts[r.attempts.indexOf(t) + 1] : undefined
  const select = (title: string, value: string, set: (id: string) => void) => (
    <label className="field">
      {title}
      <select value={value} onChange={(e) => set(e.target.value)}>
        {linked.map((a) => (
          <option key={a.id} value={a.id}>
            {label(a)} · {outcome(a)} · {precise(a.anchor_ms!)}
          </option>
        ))}
      </select>
    </label>
  )
  const title = {
    trim: 'Adjust in and out',
    move_anchor: 'Move submit marker',
    split: 'Split take',
    add: 'Mark a take manually',
    pair: 'Choose two takes',
    merge: 'Merge adjacent takes',
  }[kind]
  const noAvailable = kind === 'add' && !zone
  const disabled =
    busy ||
    noAvailable ||
    (kind === 'pair' && (!left || !right || left === right)) ||
    (kind === 'merge' && !next)
  async function apply() {
    const command: Edit = { op: kind, id: t?.id }
    if (kind === 'pair') {
      delete command.id
      command.left = left
      command.right = right
    }
    if (kind === 'add' || kind === 'trim') {
      if (!zone || !Number.isFinite(start + end) || start < zone[0] || end > zone[1] || end <= start) {
        setError('Select a start and a later end inside the permitted range.')
        return
      }
      if (kind === 'add') delete command.id
      command.start_ms = start
      command.end_ms = end
    }
    if (kind === 'move_anchor' || kind === 'split' || withMarker) {
      if (!Number.isFinite(at) || at < markerMin || at > markerMax) {
        setError('Put the marker inside this range.')
        return
      }
      if (kind === 'add') command.anchor_ms = at
      else command.at_ms = at
    }
    try {
      const next = await edit(command)
      saved(next)
      close()
    } catch (e) {
      setError(safeMessage(e))
    }
  }
  return (
    <Modal close={close} title={title} busy={busy}>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          void apply()
        }}
      >
        {kind === 'pair' && (
          <>
            <p>
              Choose matching actions only. Each take needs a submit marker. You can move it in the
              inspector.
            </p>
            {linked.length < 2 ? (
              <Banner>Set markers on two different takes first.</Banner>
            ) : (
              <>
                {!!r.suggestions?.length && (
                  <div className="small">
                    Possible matches. Confirm that both show the same task.
                    <div className="actions">
                      {r.suggestions.map(({ left: a, right: b }) => (
                        <button
                          key={a + '-' + b}
                          type="button"
                          className="secondary"
                          aria-pressed={a === left && b === right}
                          onClick={() => {
                            setLeft(a)
                            setRight(b)
                          }}
                        >
                          Take {shortId(a)} + {shortId(b)}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {select('Left player', left, setLeft)}
                {select('Right player', right, setRight)}
              </>
            )}
          </>
        )}
        {kind === 'merge' && next && t && (
          <p>
            Combine {label(t)} and {label(next)} into one continuous range from {precise(t.start_ms)} to{' '}
            {precise(next.end_ms)}. This includes any gap. You’ll need to review the result.
          </p>
        )}
        {noAvailable && (
          <Banner>
            All included footage is already assigned. Split a take or adjust an existing range first.
          </Banner>
        )}
        {(kind === 'add' || kind === 'trim') && zone && (
          <>
            {free.length > 1 && kind === 'add' && (
              <label className="field">
                Available footage
                <select
                  value={zone[0]}
                  onChange={(e) => {
                    const next = free.find((s) => s[0] === Number(e.target.value))!
                    setZone(next)
                    setStart(next[0])
                    setEnd(next[1])
                    setAt(next[0])
                  }}
                >
                  {free.map((span) => (
                    <option value={span[0]} key={span[0]}>
                      {timeRange(span)}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <p className="small">
              Available: {timeRange(zone)}. Out points exclude the frame at that time.
            </p>
            <div className="trim-row">
              <Seconds
                id="trim-in"
                label="In"
                value={start}
                min={zone[0]}
                max={zone[1] - 1}
                onChange={setStart}
              />
              <input
                aria-label="Drag in point"
                type="range"
                min={zone[0]}
                max={zone[1] - 1}
                step={1}
                value={Number.isFinite(start) ? start : zone[0]}
                onChange={(e) => setStart(Math.min(end - 1, e.target.valueAsNumber))}
              />
            </div>
            <div className="trim-row">
              <Seconds
                id="trim-out"
                label="Out"
                value={end}
                min={zone[0] + 1}
                max={zone[1]}
                onChange={setEnd}
              />
              <input
                aria-label="Drag out point"
                type="range"
                min={zone[0] + 1}
                max={zone[1]}
                step={1}
                value={Number.isFinite(end) ? end : zone[1]}
                onChange={(e) => setEnd(Math.max(start + 1, e.target.valueAsNumber))}
              />
            </div>
            <div className="actions compact">
              <button
                type="button"
                className="link"
                disabled={time < zone[0] || time >= end}
                onClick={() => setStart(time)}
              >
                Set in to playhead
              </button>
              <button
                type="button"
                className="link"
                disabled={time > zone[1] || time <= start}
                onClick={() => setEnd(time)}
              >
                Set out to playhead
              </button>
            </div>
            {kind === 'add' && (
              <label className="check">
                <input
                  type="checkbox"
                  checked={withMarker}
                  onChange={(e) => {
                    setWithMarker(e.target.checked)
                    setAt(clamp(time, start, end - 1))
                  }}
                />
                Include a submit marker
              </label>
            )}
          </>
        )}
        {(kind === 'move_anchor' || kind === 'split' || withMarker) && (
          <>
            <p className="small">
              {kind === 'split'
                ? 'Both parts will need review.'
                : 'Choose the frame where the action starts.'}{' '}
              Source playhead: {precise(time)}.
            </p>
            <Seconds
              id="marker-position"
              label={kind === 'split' ? 'Split at' : 'Action'}
              value={at}
              min={markerMin}
              max={markerMax}
              onChange={setAt}
            />
            <button
              className="link"
              type="button"
              disabled={time < markerMin || time > markerMax}
              onClick={() => setAt(time)}
            >
              Use current playhead
            </button>
          </>
        )}
        {error && <Banner error>{error}</Banner>}
        <div className="actions end">
          <button type="button" className="secondary" disabled={busy} onClick={close}>
            Cancel
          </button>
          <button className="primary" disabled={disabled}>
            {busy
              ? 'Saving…'
              : kind === 'pair'
                ? 'Compare selected'
                : kind === 'add'
                  ? 'Add take'
                  : 'Apply change'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

function ClipPreview({ url, clip, watched }: { url: string; clip: Clip; watched: () => void }) {
  const [start, end] = clip.range_ms
  const [el, setEl] = useState<HTMLVideoElement | null>(null)
  const [time, setTime] = useState(start)
  const [playing, setPlaying] = useState(false)
  const [error, setError] = useState(false)
  useEffect(() => {
    if (!el || !playing) return
    let frame = 0
    function next() {
      if (!el) return
      const now = Math.round(el.currentTime * 1000)
      if (now >= end) {
        el.pause()
        el.currentTime = (end - 1) / 1000
        setTime(end - 1)
        return
      }
      setTime(now)
      frame = requestAnimationFrame(next)
    }
    frame = requestAnimationFrame(next)
    return () => cancelAnimationFrame(frame)
  }, [el, playing, end])
  return (
    <div className="clip-preview">
      <video
        muted
        playsInline
        ref={setEl}
        src={url}
        preload="auto"
        aria-label={'Preview ' + clip.file}
        onError={() => setError(true)}
        onLoadedMetadata={(e) => {
          e.currentTarget.currentTime = start / 1000
        }}
        onPlaying={() => {
          setPlaying(true)
          watched()
        }}
        onPause={() => setPlaying(false)}
      />
      <div className="play-strip">
        <button
          className="icon-btn"
          aria-label={playing ? 'Pause preview' : 'Play preview'}
          disabled={!el || error}
          onClick={() => {
            if (!el) return
            if (playing) el.pause()
            else {
              if (el.currentTime * 1000 >= end - 30 || el.currentTime * 1000 < start)
                el.currentTime = start / 1000
              void el.play().catch(() => setError(true))
            }
          }}
        >
          {playing ? <Pause /> : <Play />}
        </button>
        <input
          aria-label="Preview source time"
          type="range"
          min={start}
          max={end - 1}
          step={1}
          value={time}
          onChange={(e) => {
            if (!el) return
            const ms = e.target.valueAsNumber
            setTime(ms)
            el.currentTime = ms / 1000
          }}
        />
        <time>{clock(time, 1)}</time>
      </div>
      {error && (
        <Banner error>Playback failed. Try reopening this project in a browser with MP4 support.</Banner>
      )}
    </div>
  )
}
export function ExportDialog({ review: r, close }: { review: Review; close: () => void }) {
  const hasDemo = r.outputs.some(isDemo)
  const hasEvidence = r.outputs.some((c) => !isDemo(c))
  const [demo, setDemo] = useState(hasDemo),
    [evidence, setEvidence] = useState(hasEvidence),
    [report, setReport] = useState(true)
  const [archive, setArchive] = useState(false)
  const [share, setShare] = useState(false)
  const [approved, setApproved] = useState(false),
    [confirmed, setConfirmed] = useState(false)
  const [seen, setSeen] = useState<string[]>([]),
    [clip, setClip] = useState<Clip>()
  const [pending, setPending] = useState(false),
    [error, setError] = useState(''),
    [job, setJob] = useState<Job>()
  const [downloaded, setDownloaded] = useState<string[]>([])
  const ranges = r.outputs.filter((c) => (isDemo(c) ? demo : evidence))
  const played = !evidence || ranges.every((c) => isDemo(c) || seen.includes(c.file))
  const ready = confirmed && ranges.length && (!evidence || (approved && played))
  function invalidate() {
    setConfirmed(false)
    setApproved(false)
    setClip(undefined)
  }
  async function exportClips() {
    if (pending || !ready) return
    setPending(true)
    setError('')
    setJob(undefined)
    setClip(undefined)
    try {
      const { job_id } = await api<StartJob>(endpoint(r.id) + '/exports', 'POST', {
        revision: r.revision,
        demo,
        evidence,
        report,
        archive,
        share_text: report && share,
        previewed: true,
        evidence_approved: approved,
        ranges: ranges.map(({ file, range_ms }) => ({ file, range_ms })),
      })
      while (true) {
        const next = await api<Job>('/v1/jobs/' + encodeURIComponent(job_id))
        setJob(next)
        if (next.done) {
          if (next.status !== 'complete' || !next.files?.length)
            throw new Error(next.error || 'Could not render the selection.')
          break
        }
        await new Promise((resolve) => setTimeout(resolve, 450))
      }
    } catch (e) {
      setError(safeMessage(e))
    } finally {
      setPending(false)
    }
  }
  const done = job?.done && job.files?.length && job.status === 'complete'
  return (
    <Modal title={done ? 'Your files are ready' : 'Export clips'} close={close} busy={pending} wide>
      {done ? (
        <div className="downloads">
          {job.notice && <Banner>{job.notice}</Banner>}
          {job.files!.some((f) => f.file.endsWith('.zip')) ? (
            <p>The ZIP keeps the report and clips together with their links intact. Extract it and review the contents before sharing.</p>
          ) : (
            <p>
              Download the files to keep them outside this project. Keep evidence clips in an{' '}
              <code>evidence/</code> folder beside the report so its links work.
            </p>
          )}
          {job.files!.map((f) => (
            <a
              key={f.file}
              href={f.url}
              download={f.file.split('/').pop()}
              onClick={() => setDownloaded((prev) => [...prev, f.file])}
            >
              {f.file.endsWith('.mp4') ? <Film /> : <FileText />}
              <span>{f.file}</span>
              {downloaded.includes(f.file) ? <Check /> : <Download />}
            </a>
          ))}
          <div className="actions end">
            <button className="primary" onClick={close}>
              Done
            </button>
          </div>
        </div>
      ) : (
        <>
          <p>
            Check the source ranges before sharing. Silent clips can still reveal personal information.
            Your original won’t change.
          </p>
          <div className="options">
            <label className="check">
              <input
                type="checkbox"
                disabled={!hasDemo || pending}
                checked={demo}
                onChange={(e) => {
                  setDemo(e.target.checked)
                  invalidate()
                }}
              />
              Clean demo
            </label>
            <label className="check">
              <input
                type="checkbox"
                disabled={!hasEvidence || pending}
                checked={evidence}
                onChange={(e) => {
                  setEvidence(e.target.checked)
                  invalidate()
                }}
              />
              Evidence
            </label>
            <label className="check">
              <input
                type="checkbox"
                disabled={pending}
                checked={report}
                onChange={(e) => setReport(e.target.checked)}
              />
              Markdown report
            </label>
          </div>
          <label className="check">
            <input
              type="checkbox"
              disabled={pending}
              checked={archive}
              onChange={(e) => setArchive(e.target.checked)}
            />
            Also bundle selected files as one ZIP.
          </label>
          {report && !sample(r) && (
            <label className="check">
              <input
                type="checkbox"
                disabled={pending}
                checked={share}
                onChange={(e) => {
                  setShare(e.target.checked)
                  setConfirmed(false)
                }}
              />
              Include my task and success cue in the report.
            </label>
          )}
          {!hasDemo && (
            <p className="small">
              No clean take selected. Mark a take manually before exporting a demo.
            </p>
          )}
          {ranges.map((c) => (
            <div className="clip-row" key={c.file}>
              <div>
                <strong>{c.file}</strong>
                <span className="mono">
                  {timeRange(c.range_ms)} · {sec(c.range_ms[1] - c.range_ms[0])}s
                </span>
              </div>
              <button
                className="secondary"
                disabled={pending}
                onClick={() => setClip(c)}
                aria-pressed={clip?.file === c.file}
                aria-label={'Preview ' + c.file}
              >
                {seen.includes(c.file) ? <Check /> : <Play />} Preview
              </button>
            </div>
          ))}
          {clip && (
            <ClipPreview
              key={clip.file}
              url={r.media_url}
              clip={clip}
              watched={() => setSeen((prev) => (prev.includes(clip.file) ? prev : [...prev, clip.file]))}
            />
          )}
          {evidence && !played && (
            <p className="small">
              Choose Preview and press Play for each evidence clip to unlock approval.
            </p>
          )}
          <label className="check">
            <input
              type="checkbox"
              disabled={!ranges.length || pending}
              checked={confirmed}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            I reviewed these exact source ranges.
          </label>
          {evidence && (
            <label className="check">
              <input
                type="checkbox"
                onChange={(e) => setApproved(e.target.checked)}
                disabled={!played || pending}
                checked={approved}
              />
              I previewed and approve exporting the evidence.
            </label>
          )}
          {error && <Banner error>{error}</Banner>}
          <div className="actions end">
            {pending && (
              <span role="status">
                <RefreshCw className="spin" /> Rendering locally…
              </span>
            )}
            <button className="primary" disabled={!ready || pending} onClick={() => void exportClips()}>
              <Download />
              Export selected files
            </button>
          </div>
        </>
      )}
    </Modal>
  )
}
