import React, { useEffect } from 'react'
import { Sparkles, ShieldAlert } from 'lucide-react'
import { useAnalytics } from '../hooks/useAnalytics'

/**
 * Temporary fail-closed view: the previous browser-to-worker path carried
 * service credentials and used unverified routes. A user-scoped gateway,
 * authorization and verified backend receipts are prerequisites for restoring
 * live controls. No catalogue counts or runtime success are fabricated here.
 */
export default function InfinityShardsPage() {
  const { trackPageView } = useAnalytics()
  useEffect(() => { trackPageView('/infinity-shards') }, [trackPageView])

  return (
    <main className="p-6 max-w-5xl mx-auto space-y-6">
      <header>
        <h1 className="text-2xl font-bold text-white flex items-center gap-2">
          <Sparkles size={22} className="text-purple-400" /> Infinity Shards
        </h1>
        <p className="text-sm text-slate-400 mt-1">Modular entity capabilities</p>
      </header>
      <section role="status" className="rounded-xl border border-slate-700 bg-slate-900 p-5">
        <h2 className="font-semibold text-slate-100 flex items-center gap-2">
          <ShieldAlert size={18} aria-hidden="true" /> Live capability controls unavailable
        </h2>
        <p className="text-sm text-slate-300 mt-3">
          Catalogue and attachment controls require a verified, user-scoped gateway.
          No capabilities can be registered, attached or invoked from this page until
          the integration is approved.
        </p>
        <p className="text-sm text-slate-400 mt-2">Runtime status: not verified.</p>
      </section>
    </main>
  )
}
