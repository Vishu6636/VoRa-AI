import { Cpu, Network, ShieldCheck } from "lucide-react";
import { HealthProbe } from "@/components/health-probe";

export default function HomePage() {
  return (
    <main className="mx-auto flex min-h-screen max-w-4xl flex-col justify-center gap-8 px-6 py-12">
      <header className="space-y-3">
        <div className="inline-flex items-center gap-2 rounded-full border border-border bg-surface px-3 py-1 text-xs font-medium text-accent">
          <span className="h-2 w-2 rounded-full bg-ok" aria-hidden="true" />
          VoRa AI · Milestone M0 Walking Skeleton
        </div>
        <h1 className="text-3xl font-bold tracking-tight text-text sm:text-4xl">
          VoRa AI — Agent Network &amp; Hardware Desk
        </h1>
        <p className="max-w-2xl text-sm leading-relaxed text-text-muted sm:text-base">
          Multi-stage semantic relevance routing for autonomous B2B agents, paired with a
          strictly read-only hardware Q&amp;A inspection engine.
        </p>
      </header>

      <HealthProbe />

      <section className="grid gap-4 sm:grid-cols-3">
        <div className="rounded-xl border border-border bg-surface p-5">
          <Network className="mb-3 h-5 w-5 text-accent" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-text">3-Stage Routing</h2>
          <p className="mt-1 text-xs leading-relaxed text-text-muted">
            SQL policy guardrails → pgvector HNSW shortlist → batched Groq LLM-as-judge reranking.
          </p>
        </div>
        <div className="rounded-xl border border-border bg-surface p-5">
          <ShieldCheck className="mb-3 h-5 w-5 text-ok" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-text">Zero-Trust Delivery</h2>
          <p className="mt-1 text-xs leading-relaxed text-text-muted">
            HMAC-SHA256 signed webhooks with nonce replay protection, SSRF defense, and data-only
            agent prompts.
          </p>
        </div>
        <div className="rounded-xl border border-border bg-surface p-5">
          <Cpu className="mb-3 h-5 w-5 text-warn" aria-hidden="true" />
          <h2 className="text-sm font-semibold text-text">Hardware Desk</h2>
          <p className="mt-1 text-xs leading-relaxed text-text-muted">
            Allow-listed read-only Linux inspection tools with grounding verification and local
            Ollama option.
          </p>
        </div>
      </section>
    </main>
  );
}
