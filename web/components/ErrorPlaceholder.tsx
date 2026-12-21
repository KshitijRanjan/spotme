import type { ApiErrorCode } from "@/lib/api";

/** Placeholder for Task 10's friendly error views. */
export default function ErrorPlaceholder({ code, onRetake }: { code: ApiErrorCode; onRetake: () => void }) {
  return (
    <div className="stack">
      <p>Something went wrong ({code}).</p>
      <button type="button" className="btn btn-secondary" onClick={onRetake}>
        Retake
      </button>
    </div>
  );
}
