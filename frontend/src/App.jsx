import { useEffect, useState } from 'react'

const BACKEND_HEALTH_URL = 'http://127.0.0.1:8000/health'

function App() {
  const [status, setStatus] = useState('checking')

  useEffect(() => {
    let cancelled = false

    async function checkBackend() {
      try {
        const response = await fetch(BACKEND_HEALTH_URL)
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`)
        }
        const data = await response.json()
        if (!cancelled) {
          setStatus(data?.status === 'ok' ? 'connected' : 'unreachable')
        }
      } catch {
        if (!cancelled) {
          setStatus('unreachable')
        }
      }
    }

    checkBackend()
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <main className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-indigo-950 text-slate-100 flex items-center justify-center p-6">
      <section className="w-full max-w-md rounded-2xl border border-white/10 bg-white/5 backdrop-blur-md p-8 text-center shadow-2xl">
        <h1 className="text-4xl font-bold tracking-tight text-white">Agentra</h1>
        <p className="mt-4 text-base font-medium">
          {status === 'checking' && (
            <span className="text-slate-300">Backend: checking...</span>
          )}
          {status === 'connected' && (
            <span className="text-emerald-400">Backend: connected</span>
          )}
          {status === 'unreachable' && (
            <span className="text-rose-400">Backend: not reachable</span>
          )}
        </p>
      </section>
    </main>
  )
}

export default App
