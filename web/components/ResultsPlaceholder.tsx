import type { Photo } from "@/lib/api";

/** Placeholder for Task 10's results grid. */
export default function ResultsPlaceholder({ photos, onRetake }: { photos: Photo[]; onRetake: () => void }) {
  return (
    <div className="stack">
      <p>
        Found {photos.length} photo{photos.length === 1 ? "" : "s"}.
      </p>
      <button type="button" className="btn btn-secondary" onClick={onRetake}>
        Retake
      </button>
    </div>
  );
}
