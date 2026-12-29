import { Icon, type IconName } from "./Icon";

const STEPS: { icon: IconName; title: string; text: string }[] = [
  { icon: "search", title: "Point it at an issue", text: "Paste a GitHub issue link. The agent reads it and explores the code." },
  { icon: "flask", title: "It fixes and tests", text: "It proposes a patch and runs the tests in an isolated sandbox." },
  { icon: "pullRequest", title: "You decide", text: "Review the change. Approve to open a pull request, or reject it." },
];

/** Three short steps that say what the app does, for someone seeing it for the first time. */
export function HowItWorks() {
  return (
    <section aria-label="How it works" className="animate-fade-up">
      <div className="text-center">
        <h1 className="text-3xl font-bold tracking-tight text-slate-900 sm:text-4xl">
          Fix GitHub issues with an{" "}
          <span className="bg-linear-to-r from-indigo-600 to-violet-600 bg-clip-text text-transparent">
            AI you stay in charge of
          </span>
        </h1>
        <p className="mx-auto mt-3 max-w-2xl text-balance text-sm leading-relaxed text-slate-600 sm:text-base">
          It does the digging and the typing. Nothing reaches your repository until you say so.
        </p>
      </div>
      <ol className="mt-7 grid gap-3 sm:grid-cols-3">
        {STEPS.map((step, index) => (
          <li
            key={step.title}
            className="relative rounded-xl border border-slate-200/80 bg-white/80 p-4 shadow-card backdrop-blur transition hover:-translate-y-0.5 hover:shadow-lift"
          >
            <div className="flex items-center gap-3">
              <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-50 text-indigo-600 ring-1 ring-inset ring-indigo-100">
                <Icon name={step.icon} className="h-[18px] w-[18px]" />
              </span>
              <span className="text-xs font-semibold uppercase tracking-wide text-slate-400">Step {index + 1}</span>
            </div>
            <h2 className="mt-3 text-sm font-semibold text-slate-900">{step.title}</h2>
            <p className="mt-1 text-xs leading-relaxed text-slate-600">{step.text}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
