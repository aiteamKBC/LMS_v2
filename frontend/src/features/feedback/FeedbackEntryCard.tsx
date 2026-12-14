import type { FormEventHandler, ReactNode } from 'react';

export function FeedbackEntryCard({ title, children }: { title: string; children: ReactNode }) {
  return <main className="relative isolate flex min-h-screen items-center justify-center overflow-hidden bg-[#f4efe9] px-4 py-8">
    <div aria-hidden="true" className="pointer-events-none absolute inset-0 scale-[1.02] bg-cover bg-center blur-[1px]"
      style={{ backgroundImage: "linear-gradient(#f7f3ed59, #f7f3ed59), url('/assets/student-home/canterbury-background.png')" }} />
    <section className="relative z-10 mx-auto w-full max-w-[420px] rounded-xl border border-foreground-200/60 bg-white p-6 shadow-[0_22px_65px_rgba(36,9,72,0.28)] sm:p-8">
      <header className="flex items-start justify-between gap-3">
        <h1 className="max-w-[220px] pt-1 text-xl font-bold leading-tight text-foreground-900">{title}</h1>
        <img src="/kbc-logo.png" alt="Kent Business College" className="h-16 w-28 shrink-0 object-contain object-right sm:h-22 sm:w-36" />
      </header>
      {children}
    </section>
  </main>;
}

export function FeedbackEmailForm({ email, label, onEmailChange, onSubmit, busy = false, children }: {
  email: string; label: string; onEmailChange: (email: string) => void;
  onSubmit: FormEventHandler<HTMLFormElement>; busy?: boolean; children?: ReactNode;
}) {
  return <form onSubmit={onSubmit} className="mt-6 space-y-4">
    <label className="block space-y-2 text-sm font-semibold text-foreground-800">
      <span className="block">{label}</span>
      <input type="email" required autoComplete="email" maxLength={320} value={email}
        onChange={event => onEmailChange(event.target.value)}
        className="w-full rounded-lg border border-foreground-300 bg-white px-3 py-2.5 text-sm font-normal text-foreground-900 outline-none focus:border-primary-500 focus:ring-2 focus:ring-primary-200" />
    </label>
    {children}
    <button type="submit" disabled={busy} className="w-full rounded-lg bg-primary-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition-colors hover:bg-primary-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-600 disabled:opacity-40">
      {busy ? 'Checking…' : 'Open feedback'}
    </button>
  </form>;
}
