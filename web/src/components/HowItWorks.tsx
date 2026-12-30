import { Icon, type IconName } from "./Icon";

const STEPS: { icon: IconName; title: string; text: string }[] = [
  { icon: "search", title: "Point it at an issue", text: "Paste a GitHub issue link. The agent reads it and explores the code." },
  { icon: "flask", title: "It fixes and tests", text: "It proposes a patch and runs the tests in an isolated sandbox." },
  { icon: "pullRequest", title: "You decide", text: "Review the change. Approve to open a pull request, or reject it." },
];

const PROMISES: { icon: IconName; text: string }[] = [
  { icon: "lock", text: "Tests run in a locked sandbox" },
  { icon: "eye", text: "You review every change" },
  { icon: "shield", text: "Never merges for you" },
];

/** The first thing a visitor sees: what the app is, the promises it makes, and how it works. */
export function HowItWorks() {
  return (
    <section aria-label="How it works" className="animate-fade-up">
      <div className="text-center">
        <p className="inline-flex items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1 text-xs font-semibold uppercase tracking-wider text-indigo-700 ring-1 ring-inset ring-indigo-100">
          <Icon name="sparkle" className="h-3.5 w-3.5" />
          AI issue resolution, human approved
        </p>
        <h1 className="mt-5 text-3xl font-bold tracking-tight text-slate-900 sm:text-5xl sm:leading-[1.1]">
          Fix GitHub issues with an{" "}
          <span className="bg-linear-to-r from-indigo-600 via-violet-600 to-fuchsia-500 bg-clip-text text-transparent dark:from-indigo-300 dark:via-violet-300 dark:to-fuchsia-300">
            AI you stay in charge of
          </span>
        </h1>
        <p className="mx-auto mt-5 max-w-2xl text-balance text-sm leading-relaxed text-slate-600 sm:text-base">
          It does the digging and the typing. Nothing reaches your repository until you say so.
        </p>
        <ul className="mt-7 flex flex-wrap items-center justify-center gap-3">
          {PROMISES.map((promise) => (
            <li
              key={promise.text}
              className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white/80 px-3 py-1.5 text-xs font-medium text-slate-700 shadow-sm backdrop-blur"
            >
              <Icon name={promise.icon} className="h-3.5 w-3.5 text-indigo-600" />
              {promise.text}
            </li>
          ))}
        </ul>
      </div>
      <ol className="mt-10 grid gap-4 sm:grid-cols-3 sm:gap-5">
        {STEPS.map((step, index) => (
          <li
            key={step.title}
            className="group relative overflow-hidden rounded-2xl border border-slate-200/80 bg-white/80 p-5 shadow-card backdrop-blur transition hover:-translate-y-1 hover:shadow-lift"
          >
            <span
              aria-hidden="true"
              className="pointer-events-none absolute -right-2 -top-4 select-none text-7xl font-black text-indigo-100/70 transition group-hover:text-indigo-200"
            >
              {index + 1}
            </span>
            <span className="relative flex h-10 w-10 items-center justify-center rounded-xl bg-linear-to-br from-indigo-500 to-violet-600 text-white shadow-md shadow-indigo-500/30">
              <Icon name={step.icon} className="h-5 w-5" />
            </span>
            <p className="relative mt-4 text-xs font-semibold uppercase tracking-wide text-slate-400">Step {index + 1}</p>
            <h2 className="relative mt-0.5 text-base font-semibold text-slate-900">{step.title}</h2>
            <p className="relative mt-1.5 text-sm leading-relaxed text-slate-600">{step.text}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
