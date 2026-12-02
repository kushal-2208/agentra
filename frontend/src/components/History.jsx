function History({ agentId }) {
  return (
    <div className="rounded-xl border border-white/10 bg-white/5 p-4 text-sm text-slate-300">
      History placeholder{agentId ? ` (Agent #${agentId})` : ''}
    </div>
  )
}

export default History
