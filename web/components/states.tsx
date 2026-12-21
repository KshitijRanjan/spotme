import type { ReactNode } from "react";
import type { ApiErrorCode } from "@/lib/api";

type StateAction = "retake" | "retry";
type ErrorCopy = { heading: string; help: string; action: StateAction; label: string };

const READ_FAIL: ErrorCopy = {
  heading: "We couldn't read that photo",
  help: "Try another one.",
  action: "retake",
  label: "Retake",
};

/** Retryable/retake-able errors. "expired" is not one: it renders <EventEnded> instead. */
export type ErrorStateCode = Exclude<ApiErrorCode, "expired">;

/** Exhaustive: adding an ApiErrorCode without an entry here is a compile error. */
export const ERROR_STATES: Record<ErrorStateCode, ErrorCopy> = {
  no_face: {
    heading: "We couldn't see a face",
    help: "Try again in good light, facing the camera.",
    action: "retake",
    label: "Retake",
  },
  bad_type: READ_FAIL,
  too_large: READ_FAIL,
  corrupt: READ_FAIL,
  rate_limited: {
    heading: "Too many tries",
    help: "Please wait a minute and try again.",
    action: "retry",
    label: "Try again",
  },
  unavailable: {
    heading: "We're having trouble connecting",
    help: "Please check your connection and try again.",
    action: "retry",
    label: "Try again",
  },
};

export function StateCard({ heading, help, children }: { heading: string; help: string; children: ReactNode }) {
  return (
    <div className="stack" role="group" aria-label={heading}>
      <h2 className="state-heading">{heading}</h2>
      <p>{help}</p>
      {children}
    </div>
  );
}

export function ErrorState({
  code,
  onRetake,
  onRetry,
}: {
  code: ErrorStateCode;
  onRetake: () => void;
  onRetry: () => void;
}) {
  const s = ERROR_STATES[code];
  return (
    <StateCard heading={s.heading} help={s.help}>
      <button type="button" className="btn btn-primary" onClick={s.action === "retry" ? onRetry : onRetake}>
        {s.label}
      </button>
    </StateCard>
  );
}

export function EmptyState({ onRetake }: { onRetake: () => void }) {
  return (
    <StateCard
      heading="No photos found yet"
      help="Try another selfie. New photos may still be uploading."
    >
      <button type="button" className="btn btn-primary" onClick={onRetake}>
        Try another selfie
      </button>
    </StateCard>
  );
}
