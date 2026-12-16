import { useCallback, useEffect, useRef, useState } from 'react'
import { clamp, type Attempt, type Review } from './model'

export type Lens = {
  mode: 'take' | 'source' | 'pair'
  key: string
  left?: Attempt
  right?: Attempt
  // The master position is always the absolute timestamp of the left player.
  start: number
  end: number
  shift: number
  initial: number
  difference: number | null
  offsetOrigin: number
}
export function paired(
  left: Attempt,
  right: Attempt,
  pause: number | null,
  flipped: boolean
): Lens | null {
  const a = flipped ? right : left,
    b = flipped ? left : right
  if (a.id === b.id || a.anchor_ms == null || b.anchor_ms == null) return null
  const shift = b.anchor_ms - a.anchor_ms
  const start = Math.max(a.start_ms, b.start_ms - shift),
    end = Math.min(a.end_ms, b.end_ms - shift)
  if (end <= start) return null
  // A delayed result on either side is not itself a disagreement.
  let difference = null
  if (
    a.outcome_ms != null &&
    b.outcome_ms != null &&
    a.outcome !== b.outcome &&
    a.outcome !== 'unknown' &&
    b.outcome !== 'unknown'
  ) {
    const first = Math.max(a.outcome_ms, b.outcome_ms - shift, a.anchor_ms + (pause ?? 0))
    if (first >= start && first < end) difference = first
  }
  return {
    mode: 'pair',
    key: 'pair-' + a.id + '-' + b.id + '-' + a.anchor_ms + '-' + shift + '-' + start + '-' + end,
    left: a,
    right: b,
    start,
    end,
    shift,
    initial: clamp(a.anchor_ms, start, end - 1),
    difference,
    offsetOrigin: a.anchor_ms,
  }
}
export function single(review: Review, attempt?: Attempt, jump?: number): Lens {
  const start = attempt?.start_ms ?? 0,
    end = attempt?.end_ms ?? review.duration_ms
  return {
    mode: attempt ? 'take' : 'source',
    key: review.id + '-' + (attempt?.id ?? 'source') + '-' + start + '-' + end,
    left: attempt,
    start,
    end,
    shift: 0,
    difference: null,
    offsetOrigin: 0,
    initial: clamp(jump ?? start, start, end - 1),
  }
}

/** Playback is driven by the first video, never by a guessed frame rate.
 * On seeking/buffering both transports stop until the same offset is ready. */
export function usePlayback(lens: Lens) {
  const master = useRef<HTMLVideoElement>(null),
    follower = useRef<HTMLVideoElement>(null)
  const [position, setPosition] = useState(lens.initial)
  const [playing, setPlaying] = useState(false)
  const [fallback, setFallback] = useState(false)
  const [error, setError] = useState('')
  const [froze, setFroze] = useState(false)
  const desired = useRef(lens.initial),
    wantsPlay = useRef(false),
    pausedOnce = useRef(false)
  const generation = useRef(0)
  const { start, end, shift, difference, mode } = lens
  const videos = useCallback(
    () =>
      [master.current, mode === 'pair' ? follower.current : null].filter(
        (v): v is HTMLVideoElement => !!v
      ),
    [mode]
  )
  const pause = useCallback(() => {
    generation.current++
    wantsPlay.current = false
    videos().forEach((v) => v.pause())
    setPlaying(false)
  }, [videos])
  const seek = useCallback(
    (ms: number) => {
      if (!Number.isFinite(ms)) return
      pause()
      const at = clamp(Math.round(ms), start, end - 1)
      desired.current = at
      videos().forEach((v, i) => {
        if (v.readyState >= 1) v.currentTime = (at + (i ? shift : 0)) / 1000
      })
      setPosition(at)
      setFroze(at === difference)
      pausedOnce.current = difference !== null && at >= difference
    },
    [start, end, shift, difference, pause, videos]
  )
  const onMetadata = useCallback(
    (v: HTMLVideoElement, index: number) => {
      v.currentTime = (desired.current + (index ? shift : 0)) / 1000
    },
    [shift]
  )
  const play = useCallback(
    (from?: number) => {
      if (from !== undefined) seek(from)
      else if (desired.current >= end - 30) seek(start)
      if (fallback) return
      setFroze(false)
      wantsPlay.current = true
      setPlaying(true)
      setError('')
      const id = ++generation.current
      const players = videos()
      const sync = () => {
        if (id !== generation.current || !wantsPlay.current) return
        if (players.some((v) => v.seeking || v.readyState < 2)) {
          requestAnimationFrame(sync)
          return
        }
        Promise.all(players.map((v) => v.play())).catch((e: Error) => {
          if (generation.current === id && e.name !== 'AbortError') {
            pause()
            setError(
              'Playback is unavailable in this browser. Try a local MP4 encoded with H.264 or use the still frames.'
            )
          }
        })
      }
      sync()
    },
    [end, videos, seek, start, pause, fallback]
  )
  const toggle = useCallback(() => {
    if (wantsPlay.current) pause()
    else play()
  }, [pause, play])
  const videoError = useCallback(() => {
    pause()
    setError('Your browser could not play this video. Showing stills from the source instead.')
    setFallback(true)
  }, [pause])

  useEffect(() => {
    setError('')
    setFallback(false)
    seek(lens.initial)
    return () => {
      generation.current++
      wantsPlay.current = false
      videos().forEach((v) => v.pause())
    }
    // Navigation is a deliberate reset. Clock events never reinitialise a lens.
  }, [lens.key, seek, videos])
  useEffect(() => {
    if (!playing) return
    let raf = 0,
      stalled = false,
      lastUpdate = 0
    const tick = (now: number) => {
      if (!wantsPlay.current) return
      const vs = videos()
      const a = vs[0],
        b = vs[1]
      if (!a) return
      if (vs.some((v) => v.ended)) {
        seek(end - 1)
        return
      }
      if (vs.some((v) => v.readyState < 2 || v.seeking)) {
        if (!stalled && vs.some((v) => !v.paused)) {
          stalled = true
          vs.forEach((v) => v.pause())
        }
      } else if (stalled) {
        stalled = false
        play()
      } else {
        const t = Math.round(a.currentTime * 1000)
        if (difference !== null && !pausedOnce.current && t >= difference) {
          seek(difference)
          return
        }
        if (t >= end) {
          seek(end - 1)
          return
        }
        if (b && Math.abs(b.currentTime * 1000 - t - shift) > 90) {
          stalled = true
          vs.forEach((v) => v.pause())
          b.currentTime = (t + shift) / 1000
        }
        desired.current = clamp(t, start, end - 1)
        if (now - lastUpdate >= 50) {
          setPosition(desired.current)
          lastUpdate = now
        }
      }
      raf = requestAnimationFrame(tick)
    }
    raf = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(raf)
  }, [playing, play, videos, start, end, difference, shift, seek])
  return {
    master,
    follower,
    position,
    playing,
    play,
    pause,
    toggle,
    seek,
    onMetadata,
    videoError,
    error,
    froze,
    fallback,
    showStills: () => {
      pause()
      setError('')
      setFallback(!fallback)
    },
  }
}
export type Playback = ReturnType<typeof usePlayback>
