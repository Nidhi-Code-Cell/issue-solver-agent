import { Icon } from "./Icon";

interface Props {
  message: string;
  onRetry?: () => void;
}

export function ErrorBanner({ message, onRetry }: Props) {
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
    >
      <Icon name="alert" className="mt-0.5 h-4 w-4 shrink-0 text-red-500" />
      <p className="min-w-0 flex-1 break-words">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="shrink-0 rounded-lg border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-800 transition hover:bg-red-100 focus:outline-none focus-visible:ring-4 focus-visible:ring-red-100"
        >
          Try again
        </button>
      )}
    </div>
  );
}
