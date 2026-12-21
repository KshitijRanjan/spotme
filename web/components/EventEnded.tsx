/** Shown once an event has expired: its photos and face data were purged. Not an error to retry. */
export default function EventEnded({ name }: { name?: string }) {
  return (
    <div className="stack">
      <div className="card fade-up stack" role="group" aria-label="This event has ended">
        {name && <p>{name}</p>}
        <h1>This event has ended</h1>
        <p>The photos were removed to protect everyone&apos;s privacy. If you need them, please contact the host.</p>
      </div>
    </div>
  );
}
