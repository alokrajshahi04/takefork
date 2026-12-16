import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AlertCircle, ArrowLeft, Keyboard, LoaderCircle, ShieldCheck, Trash2, X } from 'lucide-react'
import { Home, JobPanel, Setup } from './start'
import { Workspace } from './review'
import { Modal, Privacy, Shortcuts } from './components'
import {
  api,
  endpoint,
  sample,
  safeMessage,
  session,
  type Job,
  type Review,
  type Session,
  type Span,
} from './model'

type Screen = 'home' | 'setup' | 'review' | 'job'
function App() {
  const [info, setInfo] = useState<Session>()
  const [review, setReview] = useState<Review>()
  const [screen, setScreen] = useState<Screen>('home')
  const [modal, setModal] = useState<'privacy' | 'keys' | 'delete' | null>(null)
  const [deleting, setDeleting] = useState<{ id: string; title: string }>()
  const [pending, setPending] = useState('Connecting to the local service…')
  const [error, setError] = useState('')
  const [scope, setScope] = useState<Span>()
  const [job, setJob] = useState<Job>()
  const [jobId, setJobId] = useState('')
  const [partial, setPartial] = useState<Review>()

  function change(next: Screen) {
    setScreen(next)
    setError('')
    window.scrollTo(0, 0)
  }
  function show(r: Review, next: Screen = 'review') {
    setReview(r)
    change(next)
  }
  async function run(status: string, operation: () => Promise<void>) {
    setPending(status)
    setError('')
    try {
      await operation()
    } catch (e) {
      setError(safeMessage(e))
    } finally {
      setPending('')
    }
  }
  function open(id: string) {
    void run('Opening project…', async () => {
      const r = await api<Review>(endpoint(id) + '/review')
      show(r, r.status === 'unscanned' && !r.task && !r.attempts.length ? 'setup' : 'review')
    })
  }
  function home() {
    setScope(undefined)
    setReview(undefined)
    change('home')
    void run('Loading local projects…', async () => setInfo(await session()))
  }
  function trySample() {
    setScope(undefined)
    void run('Opening the staged recording…', async () =>
      show(await api<Review>('/v1/sample', 'POST', {}))
    )
  }
  function upload(file: File) {
    if (file.size > 2 * 1024 ** 3 || !file.size) {
      setError('Select a non-empty MP4 or WebM up to 2 GiB. Trim or convert it locally first.')
      return
    }
    if (info?.available_bytes && file.size + 64 * 1024 ** 2 > info.available_bytes) {
      setError('Not enough space for a local copy. Free up disk space or trim the clip first.')
      return
    }
    setScope(undefined)
    void run('Checking the recording on this device…', async () =>
      show(await api<Review>('/v1/projects', 'POST', file), 'setup')
    )
  }
  useEffect(() => {
    void run('Starting TakeFork…', async () => {
      const s = await session()
      setInfo(s)
      if (s.project_id) {
        const r = await api<Review>(endpoint(s.project_id) + '/review')
        show(r, r.status === 'unscanned' && !r.task && !r.attempts.length ? 'setup' : 'review')
      }
    })
  }, [])
  useEffect(() => {
    if (!jobId || !review?.id) return
    const pid = review.id
    const base = '/v1/jobs/' + encodeURIComponent(jobId)
    const stream = new EventSource(base + '/events')
    let closed = false,
      last = 0
    async function receive(next: Job) {
      if (closed || (next.seq !== undefined && next.seq <= last)) return
      last = next.seq ?? last + 1
      setJob(next)
      if (next.done) {
        stream.close()
        closed = true
        try {
          const latest = await api<Review>(endpoint(pid) + '/review')
          show(latest)
          if (next.error) setError(next.error)
          else if (next.status !== 'complete')
            setError('Analysis ' + next.status + '. Review saved results or prepare a new plan.')
        } catch (e) {
          setError(safeMessage(e))
        }
        setJobId('')
      }
    }
    stream.onmessage = (e) => {
      void receive(JSON.parse(e.data))
    }
    stream.onerror = () => {
      if (!closed)
        void api<Job>(base)
          .then(receive)
          .catch(() => setError('Job status unavailable. Retrying the local connection…'))
    }
    return () => {
      closed = true
      stream.close()
    }
  }, [jobId, review?.id])
  const busy = !!pending
  const running = !!jobId && screen === 'job'
  return (
    <>
      <header className="masthead">
        <div>
          <button
            className="brand"
            onClick={home}
            disabled={running || busy}
            aria-label="TakeFork projects"
          >
            <img src="./fork.svg" alt="" />
            TakeFork
          </button>
          {review && (
            <button className="link projects" disabled={running || busy} onClick={home}>
              <ArrowLeft />
              Projects
            </button>
          )}
          <div className="mast-actions">
            <span
              className={'badge ' + (review && sample(review) ? 'fixture' : '')}
              title={
                review && sample(review)
                  ? 'Staged recording with hand labels, no model calls'
                  : 'Local review'
              }
            >
              {review && sample(review)
                ? 'Sample replay'
                : running
                  ? 'Analysing'
                  : review?.origin === 'live'
                    ? 'Live analysis'
                    : 'Local only'}
            </span>
            {screen === 'review' && (
              <button
                className="icon-btn"
                aria-label="Keyboard shortcuts"
                title="Keyboard shortcuts"
                onClick={() => setModal('keys')}
              >
                <Keyboard />
              </button>
            )}
            <button
              className="link privacy-btn"
              title="Data handling"
              aria-label="Privacy and data handling"
              onClick={() => setModal('privacy')}
            >
              <ShieldCheck />
              <span>Privacy</span>
            </button>
          </div>
        </div>
      </header>
      {pending && (
        <div className="pending" role="status">
          <LoaderCircle className="spin" />
          {pending}
        </div>
      )}
      {error && (
        <div className="errorbar" role="alert">
          <AlertCircle />
          <span>{error}</span>
          <button className="icon-btn" aria-label="Dismiss error" onClick={() => setError('')}>
            <X />
          </button>
        </div>
      )}
      {info && screen === 'home' && (
        <Home
          info={info}
          busy={busy}
          trySample={trySample}
          file={upload}
          open={open}
          privacy={() => setModal('privacy')}
          remove={(id, title) => {
            setDeleting({ id, title })
            setModal('delete')
          }}
        />
      )}
      {!info && !busy && (
        <main>
          <button className="secondary" onClick={() => location.reload()}>
            Retry connection
          </button>
        </main>
      )}
      {info && review && screen === 'setup' && (
        <Setup
          key={review.id}
          review={review}
          info={info}
          showReview={show}
          onJob={(id) => {
            setJobId(id)
            setPartial(undefined)
            setJob({ status: 'queued', stage: 'analysis', done: false })
            change('job')
          }}
          busy={busy}
          trySample={trySample}
          span={scope}
          back={() => {
            if (review.task || review.attempts.length) change('review')
            else home()
          }}
        />
      )}
      {review && screen === 'review' && (
        <Workspace
          key={review.id}
          review={review}
          reload={() => open(review.id)}
          update={setReview}
          plan={(span) => {
            setScope(span)
            change('setup')
          }}
        />
      )}
      {review && screen === 'job' && job && (
        <>
          <div className="job-wrap">
            <JobPanel
              job={job}
              control={(action) =>
                void run('Updating job…', async () => {
                  const current = await api<Job>(
                    '/v1/jobs/' + encodeURIComponent(jobId) + '/control',
                    'POST',
                    { action }
                  )
                  setJob(current)
                })
              }
              showPartial={() =>
                void run('Reading partial results…', async () =>
                  setPartial(await api<Review>(endpoint(review.id) + '/review'))
                )
              }
              secondary={
                job.done && (
                  <button className="secondary" onClick={() => open(review.id)}>
                    Review saved results
                  </button>
                )
              }
            />
          </div>
          {partial && (
            <Workspace
              key={'partial-' + partial.revision}
              review={partial}
              readOnly
              update={() => {}}
              reload={() => {}}
              plan={() => {}}
            />
          )}
        </>
      )}
      {modal === 'privacy' && (
        <Modal title="Privacy and data handling" close={() => setModal(null)}>
          <Privacy />
        </Modal>
      )}
      {modal === 'keys' && (
        <Modal title="Keyboard shortcuts" close={() => setModal(null)}>
          <Shortcuts />
        </Modal>
      )}
      {modal === 'delete' && deleting && (
        <Modal title="Delete local project?" busy={busy} close={() => setModal(null)}>
          <p>
            Remove <b>{deleting.title}</b>, its working copy, frame cache, saved decisions and generated
            previews. Download any exports you want to keep first. Your original and files you already
            downloaded stay untouched.
          </p>
          <div className="actions end">
            <button className="secondary" disabled={busy} onClick={() => setModal(null)}>
              Cancel
            </button>
            <button
              className="primary"
              disabled={busy}
              onClick={() =>
                void run('Removing project…', async () => {
                  setModal(null)
                  await api(endpoint(deleting.id), 'DELETE', { confirm: true })
                  setInfo(await session())
                })
              }
            >
              <Trash2 />
              Delete project
            </button>
          </div>
        </Modal>
      )}
    </>
  )
}

createRoot(document.getElementById('root')!).render(<App />)
