import { useState } from 'react'
import History from '../components/History'

const AGENTS = [
  { id: 1, name: 'Support Bot' },
  { id: 2, name: 'Data Analyzer' },
  { id: 3, name: 'Code Helper' },
]

export default function HistoryPreviewApp() {
  const [agentId, setAgentId] = useState(1)
  const [refreshKey, setRefreshKey] = useState(0)

  return (
    <main className="min-h-screen bg-gradient-to-br from-slate-950 via-slate-900 to-indigo-950 p-4 text-slate-100 sm:p-8">
      <div className="mx-auto max-w-3xl space-y-5">
        <header className="flex flex-col gap-4 rounded-2xl border border-white/10 bg-white/5 p-5 backdrop-blur-md sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h1 className="text-xl font-bold tracking-tight text-white">
              History Component Preview
            </h1>
            <p className="mt-1 text-xs text-slate-400">
              Standalone test page for Member 2 (not part of Member 3&apos;s dashboard)
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {AGENTS.map((agent) => {
              const selected = agent.id === agentId
              return (
                <button
                  key={agent.id}
                  type="button"
                  onClick={() => setAgentId(agent.id)}
                  className={`cursor-pointer rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                    selected
                      ? 'border-indigo-400/60 bg-indigo-500/25 text-white'
                      : 'border-white/10 bg-white/5 text-slate-300 hover:bg-white/10'
                  }`}
                >
                  #{agent.id} {agent.name}
                </button>
              )
            })}

            <button
              type="button"
              onClick={() => setRefreshKey((prev) => prev + 1)}
              className="cursor-pointer rounded-lg border border-emerald-400/40 bg-emerald-500/20 px-3 py-1.5 text-xs font-semibold text-emerald-200 transition hover:bg-emerald-500/30"
            >
              Refresh
            </button>
          </div>
        </header>

        <History agentId={agentId} refreshKey={refreshKey} />
      </div>
    </main>
  )
}
