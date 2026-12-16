import { useEffect, useId, useRef, type ReactNode } from 'react'
import { X, TriangleAlert, ShieldCheck, PanelTop, HardDrive, VolumeX, ArrowUpRight } from 'lucide-react'
import { clock, sec, type Review } from './model'

export function Modal({
  title,
  close,
  children,
  wide = false,
  busy = false,
}: {
  title: string
  close: () => void
  children: ReactNode
  wide?: boolean
  busy?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current!
    const trigger = document.activeElement as HTMLElement | null
    dialog.showModal()
    return () => {
      dialog.close()
      trigger?.focus({ preventScroll: true })
    }
  }, [])
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      className={wide ? 'modal wide' : 'modal'}
      onCancel={(e) => {
        e.preventDefault()
        if (!busy) close()
      }}
    >
      <header>
        <h2 id={id}>{title}</h2>
        <button
          className="icon-btn"
          type="button"
          title="Close"
          aria-label="Close"
          onClick={close}
          disabled={busy}
        >
          <X />
        </button>
      </header>
      <div className="modal-body">{children}</div>
    </dialog>
  )
}
export function Privacy() {
  return (
    <div className="explain">
      <h3>
        <HardDrive />
        Local by default
      </h3>
      <p>
        TakeFork makes a managed copy of the recording and stores analysis, thumbnails and edits on this
        device. Sample replay and manual review make no model calls. There’s no telemetry or automatic
        sharing.
      </p>
      <h3>
        <VolumeX />
        Silent clips
      </h3>
      <p>
        This release previews video muted. It sends no audio for analysis and removes sound from exported
        clips. The original recording is never modified.
      </p>
      <h3>
        <ShieldCheck />
        Only if you approve
      </h3>
      <p>
        Gemini analysis sends selected images, your task, success cue and visible checks to Google using
        your key. There is no automatic redaction. Free-tier submissions may be used to improve Google
        products. Requests can cost money even if they time out.
      </p>
      <p>
        Use your own authorised footage. Deleting a project removes local project data, not saved
        downloads or information already sent to Google.
      </p>
      <a href="https://ai.google.dev/gemini-api/terms" target="_blank" rel="noreferrer">
        Google API terms <ArrowUpRight />
      </a>
    </div>
  )
}
export function Shortcuts() {
  return (
    <div className="keys">
      {[
        ['Space', 'Play / pause'],
        ['←   →', 'Step the playhead'],
        ['Shift + ←   →', 'Move by one second'],
        ['J   K', 'Previous / next take'],
        ['C', 'Compare takes'],
        ['Esc', 'Close a dialog or comparison'],
      ].map(([k, value]) => (
        <div key={k}>
          <span>{value}</span>
          <kbd>{k}</kbd>
        </div>
      ))}
      <p className="small">
        Shortcuts are off when typing, adjusting a slider, or using a dialog. Use Tab and Enter to reach
        all controls.
      </p>
    </div>
  )
}
export function Banner({ children, error = false }: { children: ReactNode; error?: boolean }) {
  return (
    <div className={'notice ' + (error ? 'error' : '')} role={error ? 'alert' : 'status'}>
      {error ? <TriangleAlert /> : <PanelTop />}
      <div>{children}</div>
    </div>
  )
}
export function Seconds({
  id,
  label,
  value,
  onChange,
  max,
  min = 0,
}: {
  id: string
  label: string
  value: number
  onChange: (time: number) => void
  max: number
  min?: number
}) {
  return (
    <label htmlFor={id} className="field">
      <span>{label} (s)</span>
      <input
        type="number"
        id={id}
        inputMode="decimal"
        step="0.001"
        min={sec(min)}
        max={sec(max)}
        key={id}
        defaultValue={sec(value)}
        onChange={(e) => onChange(Math.round(e.currentTarget.valueAsNumber * 1000))}
        ref={(el) => {
          if (
            el &&
            el !== document.activeElement &&
            Number.isFinite(value) &&
            Number(el.value) !== sec(value)
          )
            el.value = String(sec(value))
        }}
      />
    </label>
  )
}
export function Meta({ review }: { review: Review }) {
  const p = review.probe
  const res = p.width + ' × ' + p.height
  return (
    <div className="media-meta">
      <span>{clock(review.duration_ms, 1)}</span>
      <span>{res}</span>
      {!!p.fps && <span>{Number(p.fps).toFixed(2).replace(/\.00$/, '')} fps</span>}
      <span>{p.codec?.toUpperCase()}</span>
    </div>
  )
}
