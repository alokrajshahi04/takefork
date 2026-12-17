import { useEffect, useState } from 'react'
import {
  ArrowLeftRight,
  ArrowRight,
  Check,
  CircleAlert,
  Columns2,
  Download,
  Flag,
  Image as Still,
  Play,
  Pause,
  Plus,
  RotateCcw,
  Scissors,
  ScanLine,
  SkipForward,
  SlidersHorizontal,
  Split,
  Undo2,
  X,
  VolumeX,
} from 'lucide-react'
import {
  api,
  clamp,
  clock,
  ConflictError,
  endpoint,
  human,
  isDemo,
  label,
  offsetText,
  outcome,
  precise,
  rangeText,
  safeMessage,
  shortId,
  sample,
  spanGaps,
  thumb,
  timeRange,
  tone,
  type Attempt,
  type Decision,
  type Edit,
  type Review,
  type Span,
} from './model'
import { type Lens, paired, single, usePlayback, type Playback } from './clock'
import { Banner } from './components'
import { EditDialog, ExportDialog, type EditorKind } from './dialogs'

function StillOrVideo({ r, lens, p, index }: { r: Review; lens: Lens; p: Playback; index: number }) {
  const t = index === 0 ? lens.left : lens.right
  const ms = index === 0 ? p.position : p.position + lens.shift
  const title = t ? label(t) : 'Source'
  const paired = lens.mode === 'pair'
  const result =
    t && sample(r) && t.outcome_ms != null && ms >= t.outcome_ms
      ? t.outcome === 'error'
        ? 'Couldn’t join'
        : t.outcome === 'success'
          ? 'You’re on the list'
          : ''
      : undefined
  return (
    <figure className="monitor">
      <figcaption>
        <span className="video-name">{title}</span>
        {t && <span className={'outcome ' + tone(t)}>{outcome(t)}</span>}
        <time data-source={t?.id || 'original'}>{clock(ms, 2)}</time>
      </figcaption>
      <div className="screen">
        {p.fallback ? (
          <img src={thumb(r, ms)} alt={'Source still at ' + precise(ms)} />
        ) : (
          <video
            key={r.id}
            aria-label={title}
            preload="auto"
            playsInline
            muted
            disablePictureInPicture
            ref={index === 0 ? p.master : p.follower}
            src={r.media_url}
            onLoadedMetadata={(e) => p.onMetadata(e.currentTarget, index)}
            onError={p.videoError}
          />
        )}
      </div>
      {paired && t && (
        <div className="caption">
          <strong>
            {result ||
              (t.outcome_ms != null && ms >= t.outcome_ms
                ? t.evidence_label || outcome(t)
                : 'Matching action')}
          </strong>
          <small>
            {t.marker_source === 'manual' ? 'Manual' : sample(r) ? 'Staged' : 'Estimated'} action ·{' '}
            {precise(t.anchor_ms!)}
          </small>
        </div>
      )}
    </figure>
  )
}

function Player({
  r,
  p,
  lens,
  changeSides,
  unpair,
  openSource,
  choosePair,
  locked,
}: {
  locked: boolean
  r: Review
  p: Playback
  lens: Lens
  changeSides: () => void
  unpair: () => void
  openSource: () => void
  choosePair: () => void
}) {
  const both = lens.mode === 'pair'
  const interval = r.pair?.divergence_ms
  const difference = lens.difference
  const offset = p.position - lens.offsetOrigin
  return (
    <section className="player" aria-label={both ? 'Synchronised comparison' : 'Playback'}>
      <div className={'screens ' + (both ? 'dual' : '')}>
        <StillOrVideo r={r} p={p} lens={lens} index={0} />
        {both && <StillOrVideo r={r} p={p} lens={lens} index={1} />}
      </div>
      <div className="transport">
        {!p.fallback && (
          <button
            className="round"
            aria-label={p.playing ? 'Pause' : 'Play'}
            title={p.playing ? 'Pause (Space)' : 'Play (Space)'}
            onClick={p.toggle}
          >
            {p.playing ? <Pause fill="currentColor" /> : <Play fill="currentColor" />}
          </button>
        )}
        <time className="now">{both ? offsetText(offset) : clock(p.position, 1)}</time>
        <div className="scrubber">
          {both && (
            <span
              className="action-mark"
              style={{ left: ((lens.offsetOrigin - lens.start) / (lens.end - lens.start)) * 100 + '%' }}
            />
          )}
          <input
            type="range"
            aria-label={both ? 'Shared offset' : 'Source playhead'}
            aria-valuetext={both ? offsetText(offset) : clock(p.position, 3)}
            min={lens.start}
            max={lens.end - 1}
            step={1}
            value={p.position}
            onChange={(e) => p.seek(e.target.valueAsNumber)}
            style={
              {
                '--progress': ((p.position - lens.start) / (lens.end - lens.start)) * 100 + '%',
              } as React.CSSProperties
            }
            onKeyDown={(e) => {
              if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
                e.preventDefault()
                p.seek(
                  p.position +
                    (e.key === 'ArrowLeft' ? -1 : 1) *
                      (e.shiftKey ? 1000 : Math.round(1000 / (r.probe.fps || 25)))
                )
              }
            }}
          />
        </div>
        <time>{both ? offsetText(lens.end - lens.offsetOrigin) : precise(lens.end)}</time>
        <button
          className="on-dark icon-btn"
          aria-label={p.fallback ? 'Use video' : 'Use stills'}
          title={p.fallback ? 'Use video' : 'Use stills'}
          onClick={p.showStills}
        >
          {p.fallback ? <Play /> : <Still />}
        </button>
      </div>
      {p.error && (
        <p className="player-error" role="alert">
          {p.error}
        </p>
      )}
      {both && (
        <>
          <div className="pair-controls">
            <button
              onClick={() => p.play(Math.max(lens.start, lens.offsetOrigin - 1000))}
              disabled={p.fallback}
            >
              <RotateCcw />
              Replay both
            </button>
            <button
              onClick={() => {
                if (difference !== null) p.seek(difference)
              }}
              disabled={difference === null}
            >
              <SkipForward />
              Jump to difference
            </button>
            <button onClick={changeSides}>
              <ArrowLeftRight />
              Flip sides
            </button>
            <button onClick={openSource}>Open source</button>
          </div>
          <div className="compare-note">
            <span role="status">
              {p.froze
                ? 'First observed difference'
                : difference === null
                  ? 'No confirmed difference'
                  : 'Aligned at the action'}
              {p.froze && interval && interval[0] !== interval[1]
                ? ' · ' + interval.map(offsetText).join(' to ')
                : ''}
            </span>
            <span>
              <button disabled={locked} onClick={choosePair}>
                Choose pair
              </button>
              <button disabled={locked} onClick={unpair}>
                Unpair
              </button>
            </span>
          </div>
        </>
      )}
    </section>
  )
}

function Timeline({
  r,
  position,
  seek,
  edit,
  active,
  locked,
}: {
  locked: boolean
  r: Review
  position: number
  seek: (ms: number) => void
  edit: () => void
  active?: Attempt
}) {
  const width = r.duration_ms
  const left = (a: number) => (a / width) * 100 + '%'
  const style = ([a, b]: Span) => ({ left: left(a), width: left(b - a) })
  const excluded = spanGaps(width, r.included || [])
  const segments = (kind: 'demo' | 'evidence') =>
    r.outputs
      .filter((c) => isDemo(c) === (kind === 'demo'))
      .map((c) => (
        <div
          key={c.file}
          className={'segment ' + kind}
          style={style(c.range_ms)}
          title={c.file + ' · ' + timeRange(c.range_ms)}
        >
          <span>
            {c.file === 'demo.mp4' ? 'Demo' : 'Evidence'} · {shortId(c.source)}
          </span>
        </div>
      ))
  const uncertain = r.attempts.filter(
    (a) => a.decision === 'needs_review' || (!a.decision && (a.review_reason || a.outcome === 'unknown'))
  )
  return (
    <section className="timeline" aria-label="Source timeline">
      <div className="bar-title">
        <h3>Timeline</h3>
        {active && (
          <button className="link" disabled={locked} onClick={edit}>
            <SlidersHorizontal />
            Adjust in / out
          </button>
        )}
      </div>
      <div className="timeline-grid">
        <div className="track-names mono">
          <span />
          <span>Source</span>
          <span>Demo</span>
          <span>Evidence</span>
          <span>Review</span>
        </div>
        <div className="tracks">
          <div className="ticks">
            {[0, 1, 2, 3, 4].map((i) => (
              <span key={i}>{clock((width * i) / 4)}</span>
            ))}
          </div>
          <div className="track-line">
            {r.attempts.map((t) => (
              <div
                key={t.id}
                className={'segment source ' + (active?.id === t.id ? 'chosen' : '')}
                style={style([t.start_ms, t.end_ms])}
              >
                <span>{label(t)}</span>
              </div>
            ))}
            {r.attempts.map(
              (t) =>
                t.anchor_ms != null && (
                  <span className="marker" key={t.id} style={{ left: left(t.anchor_ms) }} />
                )
            )}
          </div>
          <div className="track-line">{segments('demo')}</div>
          <div className="track-line">{segments('evidence')}</div>
          <div className="track-line">
            {uncertain.map((t) => (
              <div key={t.id} className="segment unresolved" style={style([t.start_ms, t.end_ms])}>
                <span>Review</span>
              </div>
            ))}
            {r.unscanned?.map((s, i) => (
              <div key={i} className="segment missed" style={style(s)}>
                <span>Unscanned</span>
              </div>
            ))}
          </div>
          {excluded.map((s, i) => (
            <span key={i} className="excluded" title={'Excluded ' + timeRange(s)} style={style(s)} />
          ))}
          <div className="needle" style={{ left: left(position) }} />
          <input
            type="range"
            className="source-track-input"
            aria-label="Seek original recording"
            aria-valuetext={precise(position)}
            min={0}
            max={width - 1}
            value={position}
            step={1}
            onChange={(e) => seek(e.target.valueAsNumber)}
            onKeyDown={(e) => {
              if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
                e.preventDefault()
                seek(
                  clamp(
                    position + (e.key === 'ArrowLeft' ? -1 : 1) * (e.shiftKey ? 1000 : 50),
                    0,
                    width - 1
                  )
                )
              }
            }}
          />
        </div>
      </div>
      {(!!excluded.length || !!r.unscanned?.length) && (
        <div className="fine zones">
          {!!excluded.length && <span>Excluded: {excluded.map(timeRange).join(', ')}</span>}
          {!!r.unscanned?.length && <span>Unscanned: {r.unscanned.map(timeRange).join(', ')}</span>}
        </div>
      )}
      <ol className="sr">
        {r.outputs.map((o) => (
          <li key={o.file}>
            {o.file} · {timeRange(o.range_ms)}
          </li>
        ))}
      </ol>
    </section>
  )
}
function Inspector({
  r,
  t,
  choose,
  adjust,
  disabled,
}: {
  r: Review
  t: Attempt
  choose: (d: Decision) => void
  adjust: (kind: EditorKind) => void
  disabled: boolean
}) {
  const seen = t.outcome_ms
  const sampleReview = sample(r)
  const raw =
    t.scores && Object.keys(t.scores).length
      ? t.scores
      : r.observations?.find((o) => o.timestamp_ms === t.outcome_ms)?.scores
  const included = r.outputs.find((c) => c.source === t.id)
  const caption =
    sampleReview && seen != null
      ? t.outcome === 'error'
        ? '“Couldn’t join”'
        : '“You’re on the list”'
      : t.outcome === 'error'
        ? 'Visible failure'
        : t.outcome === 'success'
          ? 'Confirmation visible'
          : 'No confirmed outcome'
  return (
    <section className="inspector">
      <h3>
        {label(t)}{' '}
        <span className="hint">
          {t.manual ? 'Edited by you' : sampleReview ? 'Hand-labelled' : 'Observed checks'}
        </span>
      </h3>
      <p className="reason">
        {seen !== null && seen !== undefined ? caption + ' at ' + precise(seen) + '. ' : ''}
        {t.decision
          ? 'Your decision: ' + outcome(t).toLowerCase() + '.'
          : t.review_reason ||
            (r.recommended_id === t.id
              ? 'Highest-ranked complete take.'
              : included
                ? 'Includes the lead-up and visible failure.'
                : 'Check the ending before export.')}
      </p>
      {t.uncertainty_ms && t.uncertainty_ms[0] !== t.uncertainty_ms[1] && (
        <p className="fine">Observed between {timeRange(t.uncertainty_ms)}.</p>
      )}
      {t.warning && <p className="small">{t.warning}</p>}
      <div className="marks">
        <span>
          {t.marker_source === 'manual' ? 'Your action' : sampleReview ? 'Submit' : 'Estimated action'}{' '}
          <b>{t.anchor_ms == null ? 'Not set' : precise(t.anchor_ms)}</b>
        </span>
        <button className="link" disabled={disabled} onClick={() => adjust('move_anchor')}>
          {t.anchor_ms == null ? 'Set' : 'Move'} submit marker
        </button>
      </div>
      <div className="decision-grid">
        {(
          [
            ['use_for_demo', 'Use for demo'],
            ['save_as_evidence', 'Save as evidence'],
            ['needs_review', 'Needs review'],
            ['ignore', 'Ignore'],
          ] as [Decision, string][]
        ).map(([action, text]) => (
          <button
            key={action}
            className="secondary"
            disabled={disabled}
            aria-pressed={t.decision === action}
            onClick={() => choose(action)}
          >
            {t.decision === action && <Check />}
            {text}
          </button>
        ))}
      </div>
      <div className="actions compact">
        <button
          className="link"
          disabled={disabled || t.end_ms - t.start_ms < 2}
          onClick={() => adjust('split')}
        >
          <Scissors />
          Split
        </button>
        <button
          className="link"
          disabled={disabled || r.attempts[r.attempts.length - 1].id === t.id}
          onClick={() => adjust('merge')}
        >
          <Split />
          Merge adjacent
        </button>
      </div>
      <details>
        <summary>{sampleReview ? 'Fixture scores' : 'Raw scores'}</summary>
        <p className="small">
          {sampleReview
            ? 'Staged sample labels, not live model output.'
            : 'Observed probabilities, not a diagnosis.'}
        </p>
        {!raw || !Object.keys(raw).length ? (
          <p className="small">No observations for this take.</p>
        ) : (
          <dl>
            {Object.entries(raw).map(([check, value]) => (
              <div key={check}>
                <dt>{human(check)}</dt>
                <dd>{typeof value === 'number' ? value.toFixed(3) : 'Unknown'}</dd>
              </div>
            ))}
          </dl>
        )}
      </details>
    </section>
  )
}
export function Workspace({
  review: r,
  update,
  reload,
  plan,
  readOnly = false,
}: {
  review: Review
  update: (r: Review) => void
  reload: () => void
  plan: (span?: Span) => void
  readOnly?: boolean
}) {
  const [selection, setSelection] = useState<string | undefined>(
    r.recommended_id ?? r.outputs.find(isDemo)?.source ?? r.attempts[0]?.id
  )
  const [mode, setMode] = useState<'source' | 'take' | 'pair'>(r.attempts.length ? 'take' : 'source')
  const [flipped, setFlipped] = useState(false)
  const [pairOffset, setPairOffset] = useState(0)
  const [busy, setBusy] = useState(false)
  const [stale, setStale] = useState(false)
  const [error, setError] = useState('')
  const [dialog, setDialog] = useState<EditorKind | 'export' | null>(null)
  const [jump, setJump] = useState<number>()
  const [inPoint, setInPoint] = useState<number | null>(null)
  const [outPoint, setOutPoint] = useState<number | null>(null)
  const [syncPoint, setSyncPoint] = useState<number | null>(null)
  const t = r.attempts.find((a) => a.id === selection) ?? r.attempts[0]
  const left = r.attempts.find((a) => a.id === r.pair?.left),
    right = r.attempts.find((a) => a.id === r.pair?.right)
  const pair = left && right ? paired(left, right, r.pair?.offset_ms ?? null, flipped) : null
  const lens = mode === 'pair' && pair ? pair : single(r, mode === 'take' ? t : undefined, jump)
  if (lens.mode === 'pair')
    lens.initial = clamp(lens.offsetOrigin + pairOffset, lens.start, lens.end - 1)
  const p = usePlayback(lens)
  const comparing = lens.mode === 'pair'
  const locked = busy || readOnly
  const demo = r.outputs.find(isDemo)
  const failed = r.attempts.some((a) => a.outcome === 'error')
  function navigate(next: 'take' | 'source', to?: Attempt, ms?: number) {
    p.pause()
    if (to) setSelection(to.id)
    setJump(ms)
    if (lens.mode === next && (!to || t?.id === to.id)) p.seek(ms ?? lens.start)
    setMode(next)
  }
  function open(kind: EditorKind | 'export') {
    p.pause()
    setDialog(kind)
    setError('')
  }
  function compare() {
    if (pair) {
      p.pause()
      setPairOffset(0)
      setMode('pair')
      if (comparing) p.seek(lens.offsetOrigin)
    } else if (!locked && r.attempts.length > 1) open('pair')
  }
  async function edit(command: Edit) {
    p.pause()
    setBusy(true)
    setError('')
    try {
      const changed = await api<Review>(endpoint(r.id) + '/review', 'PATCH', {
        revision: r.revision,
        edit: command,
      })
      update(changed)
      if (comparing && !changed.pair) setMode('take')
      return changed
    } catch (e) {
      setError(safeMessage(e))
      if (e instanceof ConflictError) setStale(true)
      throw e
    } finally {
      setBusy(false)
    }
  }
  function mark(which: 'in' | 'out' | 'sync') {
    if (locked || lens.mode !== 'source') return
    p.pause()
    if (which === 'in') setInPoint(p.position)
    else if (which === 'out') setOutPoint(p.position)
    else setSyncPoint(p.position)
  }
  const rangeReady = inPoint !== null && outPoint !== null && inPoint < outPoint
  const scope = r.included?.length ? r.included : [[0, r.duration_ms]]
  const fitsScope = rangeReady && scope.some(([a, b]) => a <= inPoint && outPoint <= b)
  const overlaps = rangeReady && r.attempts.some((a) => a.start_ms < outPoint && a.end_ms > inPoint)
  const validSync = syncPoint === null || (rangeReady && syncPoint >= inPoint && syncPoint < outPoint)
  const canSaveCut = rangeReady && fitsScope && !overlaps && validSync && !locked
  function clearMarks() {
    setInPoint(null)
    setOutPoint(null)
    setSyncPoint(null)
  }
  async function saveCut(decision: 'use_for_demo' | 'save_as_evidence') {
    if (!canSaveCut || inPoint === null || outPoint === null) return
    try {
      const next = await edit({
        op: 'add',
        start_ms: inPoint,
        end_ms: outPoint,
        ...(syncPoint === null ? {} : { anchor_ms: syncPoint }),
        decision,
      })
      const added = next.attempts.find((a) => !r.attempts.some((old) => old.id === a.id))
      if (added) setSelection(added.id)
      clearMarks()
    } catch {
      // Keep the marks so the user can correct or retry the edit.
    }
  }
  function simple(command: Edit) {
    void edit(command).catch(() => {})
  }
  useEffect(() => {
    function keydown(e: KeyboardEvent) {
      const el = e.target as HTMLElement
      if (
        e.defaultPrevented ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        document.querySelector('dialog[open]') ||
        el?.closest('input, textarea, select, [contenteditable], [role="textbox"]')
      )
        return
      if (e.code === 'Space') {
        if (el?.closest('button, a, summary')) return
        e.preventDefault()
        p.toggle()
      } else if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        e.preventDefault()
        p.seek(
          p.position +
            (e.key === 'ArrowLeft' ? -1 : 1) *
              (e.shiftKey ? 1000 : Math.round(1000 / (r.probe.fps || 25)))
        )
      } else if (lens.mode === 'source' && ['i', 'o'].includes(e.key.toLowerCase())) {
        e.preventDefault()
        mark(e.key.toLowerCase() === 'i' ? 'in' : 'out')
      } else if (['j', 'k'].includes(e.key.toLowerCase()) && t) {
        const index = r.attempts.indexOf(t) + (e.key.toLowerCase() === 'j' ? -1 : 1)
        const a = r.attempts[index]
        if (a) navigate('take', a, a.outcome_ms ?? a.start_ms)
      } else if (e.key.toLowerCase() === 'c') compare()
      else if (e.key === 'Escape' && comparing) navigate('take', t)
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  })
  return (
    <main className="workspace">
      <div className="doc-head">
        <div className="doc-title">
          <h1>{r.task || r.title}</h1>
          <div className="media-meta">
            {r.task && <span>{r.title}</span>}
            <span>{precise(r.duration_ms)} source</span>
            <span>
              <VolumeX />
              Silent
            </span>
            <span>{r.origin === 'manual' ? 'Manual review' : human(r.status)}</span>
            {r.edits?.length ? <span>Rev. {r.revision}</span> : null}
          </div>
        </div>
        <div className="actions">
          <button
            className="secondary"
            disabled={!r.can_undo || locked}
            onClick={() => simple({ op: 'undo' })}
          >
            <Undo2 />
            Undo
          </button>
          {!sample(r) && (
            <button
              className="secondary"
              onClick={() => {
                p.pause()
                plan()
              }}
              disabled={locked}
            >
              <ScanLine /> {r.origin === 'live' ? 'Rescan' : 'Optional analysis'}
            </button>
          )}
          <button
            className="primary"
            disabled={locked || !r.outputs.length}
            onClick={() => open('export')}
          >
            <Download />
            Export
          </button>
        </div>
      </div>
      {!!r.conflicts?.length && (
        <Banner error>
          {r.conflicts.length} edit(s) could not be reapplied to this scope. Check affected footage
          before exporting.
        </Banner>
      )}
      {r.origin === 'live' && r.usage?.requests != null && (
        <p className="fine">
          {r.usage.requests} requests ·{' '}
          {r.usage.total_input_tokens == null
            ? 'Total usage unavailable'
            : r.usage.total_input_tokens + ' input tokens'}
        </p>
      )}
      {['partial', 'blocked', 'cancelled', 'paused', 'failed'].includes(r.status) && (
        <Banner error>
          {r.errors?.[0]?.message || 'Analysis did not finish.'} Check the unscanned ranges. Review
          manually or rescan with a new plan.
        </Banner>
      )}
      {error && (
        <Banner error>
          {error}{' '}
          {stale && (
            <button
              className="link"
              onClick={() => {
                setStale(false)
                setError('')
                reload()
              }}
            >
              Reload review
            </button>
          )}
        </Banner>
      )}
      <div className="workspace-grid">
        <div className="preview-pane">
          <div className="viewer-tools">
            <div className="segmented">
              <button
                aria-pressed={lens.mode === 'take'}
                disabled={!t}
                onClick={() => navigate('take', t)}
              >
                Take
              </button>
              <button
                aria-pressed={lens.mode === 'source'}
                onClick={() => navigate('source', undefined, p.position)}
              >
                Source
              </button>
            </div>
            {comparing ? (
              <button className="compare-btn" onClick={() => navigate('take', t)}>
                <X />
                Close comparison
              </button>
            ) : (
              r.attempts.length >= 2 && (
                <button className="compare-btn" onClick={compare}>
                  <Columns2 />
                  {pair ? 'Compare takes' : 'Choose pair'}
                </button>
              )
            )}
          </div>
          <Player
            r={r}
            p={p}
            lens={lens}
            locked={locked}
            choosePair={() => open('pair')}
            changeSides={() => {
              p.pause()
              setPairOffset(p.position - lens.offsetOrigin)
              setFlipped(!flipped)
            }}
            unpair={() => simple({ op: 'unpair' })}
            openSource={() => navigate('source', undefined, p.position)}
          />
          {lens.mode === 'source' && !sample(r) && (
            <section className="cut-panel" aria-label="Mark a clip">
              <div className="cut-header">
                <div><span className="kicker">MANUAL CUT</span><h3>Mark a clip</h3></div>
                <span className="badge">No API key</span>
              </div>
              <p className="fine">Scrub to the start and end. Mark the same action in both takes if you want side-by-side playback.</p>
              <div className="cut-marks">
                <button className="secondary" disabled={locked} onClick={() => mark('in')}>
                  <span>Set in <kbd>I</kbd></span><time>{inPoint === null ? 'Not set' : precise(inPoint)}</time>
                </button>
                <button className="secondary" disabled={locked} onClick={() => mark('out')}>
                  <span>Set out <kbd>O</kbd></span><time>{outPoint === null ? 'Not set' : precise(outPoint)}</time>
                </button>
                <button className="secondary" disabled={locked} onClick={() => mark('sync')}>
                  <span>Sync point</span><time>{syncPoint === null ? 'Optional' : precise(syncPoint)}</time>
                </button>
              </div>
              <p className="fine" aria-live="polite">
                {inPoint !== null && outPoint !== null && !rangeReady ? 'Out must be after In.'
                  : rangeReady && !fitsScope ? 'The cut extends beyond the included footage.'
                  : overlaps ? 'This range overlaps an existing take. Adjust the marks or trim that take.'
                  : !validSync && rangeReady ? 'Put the sync point inside the cut or clear it.'
                  : rangeReady ? precise(outPoint - inPoint) + ' selected. Choose what this clip is for.'
                  : 'No clip selected yet. Keep watching or drag the playhead.'}
              </p>
              {rangeReady && (
                <div className="cut-range" aria-hidden="true">
                  <span style={{left: (inPoint / r.duration_ms * 100) + '%', width: ((outPoint - inPoint) / r.duration_ms * 100) + '%'}} />
                </div>
              )}
              <div className="cut-actions">
                <button className="primary" disabled={!canSaveCut} onClick={() => void saveCut('use_for_demo')}>
                  <Check /> {demo ? 'Replace demo' : 'Keep as demo'}
                </button>
                <button className="secondary" disabled={!canSaveCut} onClick={() => void saveCut('save_as_evidence')}><Flag /> Save evidence</button>
                {syncPoint !== null && <button type="button" className="link" onClick={() => setSyncPoint(null)}>Clear sync</button>}
                {(inPoint !== null || outPoint !== null) && <button type="button" className="link" onClick={clearMarks}>Clear marks</button>}
              </div>
            </section>
          )}
          <Timeline
            r={r}
            active={t}
            locked={locked}
            position={p.position}
            seek={(ms) => {
              if (ms >= lens.start && ms < lens.end) p.seek(ms)
              else navigate('source', undefined, ms)
            }}
            edit={() => open('trim')}
          />
          {!sample(r) && (
            <button
              disabled={locked}
              className="link"
              onClick={() => {
                p.pause()
                plan([Math.max(0, p.position - 1000), Math.min(r.duration_ms, p.position + 1000)])
              }}
            >
              <Flag />
              Check two seconds around the playhead <ArrowRight />
            </button>
          )}
        </div>
        <aside className="takes-pane">
          <section className="takes">
            <div className="bar-title">
              <h3>
                Attempts <span className="counter">{r.attempts.length}</span>
              </h3>
              <button className="link" disabled={locked} onClick={() => open('add')}>
                <Plus />
                {r.attempts.length ? 'Mark take' : 'Mark a take manually'}
              </button>
            </div>
            {r.attempts.length === 0 && (
              <p className="reason">
                No clips yet. Use the cut controls below playback, or enter exact times manually.
              </p>
            )}
            {r.attempts.map((a) => (
              <button
                className="take-card"
                key={a.id}
                aria-pressed={a === t}
                onClick={() => navigate('take', a, a.outcome_ms ?? a.anchor_ms ?? a.start_ms)}
              >
                <img loading="lazy" src={thumb(r, a.outcome_ms ?? a.anchor_ms ?? a.start_ms)} alt="" />
                <span className="take-copy">
                  <span className="take-title">
                    <strong>{label(a)}</strong>
                    <span className={'outcome ' + tone(a)}>{outcome(a)}</span>
                  </span>
                  <span className="mono">{rangeText([a.start_ms, a.end_ms])}</span>
                  <span className={'mini ' + (demo?.source === a.id ? 'success' : '')}>
                    {demo?.source === a.id
                      ? a.decision === 'use_for_demo'
                        ? 'Your demo'
                        : 'Recommended demo'
                      : r.outputs.some((o) => o.source === a.id)
                        ? 'Evidence clip'
                        : a.review_reason
                          ? 'Check ending'
                          : a.manual
                            ? 'Manual edit'
                            : a.outcome === 'error'
                              ? 'Visible failure'
                              : 'Not selected'}
                  </span>
                </span>
              </button>
            ))}
            {r.attempts.length > 0 && !demo && (
              <p className="small">
                <CircleAlert />
                No clean take selected. Review one manually to enable demo export.
              </p>
            )}
            {demo && !failed && !r.outputs.some((c) => !isDemo(c)) && (
              <p className="small">
                {r.origin === 'manual'
                  ? 'No evidence selected.'
                  : 'No failed take found in the analysed footage.'}
              </p>
            )}
            {r.attempts.length === 1 && (
              <p className="small">Comparison needs another attempt at the same action.</p>
            )}
          </section>
          {t && (
            <Inspector
              r={r}
              t={t}
              disabled={locked}
              choose={(d) => simple({ op: d, id: t.id })}
              adjust={open}
            />
          )}
        </aside>
      </div>
      {dialog === 'export' ? (
        <ExportDialog review={r} close={() => setDialog(null)} />
      ) : (
        dialog && (
          <EditDialog
            kind={dialog}
            review={r}
            attempt={t}
            time={comparing && t?.id === lens.right?.id ? p.position + lens.shift : p.position}
            close={() => setDialog(null)}
            edit={edit}
            busy={busy}
            saved={(next) => {
              if (dialog === 'pair') {
                setPairOffset(0)
                setMode('pair')
                setFlipped(false)
              }
              if (dialog === 'add') {
                const added = next.attempts.find((a) => !r.attempts.some((prev) => prev.id === a.id))
                if (added) navigate('take', added, added.start_ms)
              }
            }}
          />
        )
      )}
    </main>
  )
}
