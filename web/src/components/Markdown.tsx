import ReactMarkdown, { type Components } from "react-markdown";

/**
 * Renders text written by the AI model. That text is untrusted: it can echo whatever an issue author
 * wrote. react-markdown never renders raw HTML and drops ``javascript:`` links; on top of that
 * images are not loaded (a remote image would tell its host who is looking at this page) and
 * links open in a new tab without handing over the opener.
 */
const COMPONENTS: Components = {
  a: ({ href, children }) =>
    href ? (
      <a
        href={href}
        target="_blank"
        rel="noreferrer noopener nofollow"
        className="font-medium text-blue-700 underline hover:text-blue-900"
      >
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
  img: ({ alt }) => <span className="italic text-slate-500">{alt ?? "image"}</span>,
  h1: ({ children }) => <h3 className="text-base font-semibold">{children}</h3>,
  h2: ({ children }) => <h3 className="text-base font-semibold">{children}</h3>,
  h3: ({ children }) => <h4 className="text-sm font-semibold">{children}</h4>,
  h4: ({ children }) => <h4 className="text-sm font-semibold">{children}</h4>,
  ul: ({ children }) => <ul className="list-disc space-y-1 pl-5">{children}</ul>,
  ol: ({ children }) => <ol className="list-decimal space-y-1 pl-5">{children}</ol>,
  blockquote: ({ children }) => (
    <blockquote className="border-l-4 border-slate-200 pl-3 text-slate-600">{children}</blockquote>
  ),
  pre: ({ children }) => (
    <pre className="overflow-x-auto rounded-md bg-slate-900 p-3 text-xs text-slate-100">{children}</pre>
  ),
  code: ({ children, className }) => (
    <code className={className ?? "rounded bg-slate-100 px-1 py-0.5 text-[0.85em] text-slate-900"}>
      {children}
    </code>
  ),
};

export function Markdown({ text }: { text: string }) {
  return (
    <div className="space-y-3 break-words text-sm leading-relaxed text-slate-800">
      <ReactMarkdown components={COMPONENTS}>{text}</ReactMarkdown>
    </div>
  );
}
