"use client";

import { useId, useState } from "react";
import styles from "./EventForm.module.css";

export type NewEvent = { name: string; driveUrl: string; expiresInDays: number };
type Props = { busy: boolean; error: string; onSubmit: (v: NewEvent) => Promise<boolean> };

// Sanity check only; the server is the authority on what a valid Drive folder link is.
const DRIVE = /^(https?:\/\/)?(drive|docs)\.google\.com\/\S+$/i;
const DRIVE_ID = /^[A-Za-z0-9_-]{10,}$/;

export function validate(name: string, link: string, days: string) {
  const errors: { name?: string; link?: string; days?: string } = {};
  const n = name.trim();
  if (!n) errors.name = "Enter an event name.";
  else if (n.length > 120) errors.name = "Keep the name to 120 characters or fewer.";
  const l = link.trim();
  if (!l) errors.link = "Paste the Google Drive folder link.";
  else if (!DRIVE.test(l) && !DRIVE_ID.test(l)) errors.link = "That doesn't look like a Google Drive folder link.";
  const d = Number(days);
  if (days.trim() === "" || !Number.isInteger(d) || d < 1 || d > 365) errors.days = "Enter a number of days from 1 to 365.";
  return errors;
}

export default function EventForm({ busy, error, onSubmit }: Props) {
  const uid = useId();
  const [name, setName] = useState("");
  const [link, setLink] = useState("");
  const [days, setDays] = useState("30");
  const [tried, setTried] = useState(false);
  const errors = tried ? validate(name, link, days) : {};

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setTried(true);
    if (Object.keys(validate(name, link, days)).length) return;
    const ok = await onSubmit({ name: name.trim(), driveUrl: link.trim(), expiresInDays: Number(days) });
    if (ok) {
      setName("");
      setLink("");
      setDays("30");
      setTried(false);
    }
  };

  const f = (k: string) => `${uid}-${k}`;
  return (
    <form className={`card ${styles.form}`} onSubmit={submit} noValidate aria-busy={busy}>
      <h2 className={styles.heading}>New event</h2>
      <div className={styles.field}>
        <label htmlFor={f("name")}>Event name</label>
        <input
          id={f("name")}
          className={styles.input}
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={200}
          autoComplete="off"
          required
          aria-invalid={!!errors.name}
          aria-describedby={errors.name ? f("name-err") : undefined}
        />
        {errors.name && (
          <p id={f("name-err")} className={styles.err}>
            {errors.name}
          </p>
        )}
      </div>
      <div className={styles.field}>
        <label htmlFor={f("link")}>Google Drive folder link</label>
        <input
          id={f("link")}
          className={styles.input}
          value={link}
          onChange={(e) => setLink(e.target.value)}
          type="url"
          inputMode="url"
          autoComplete="off"
          spellCheck={false}
          placeholder="https://drive.google.com/drive/folders/…"
          required
          aria-invalid={!!errors.link}
          aria-describedby={errors.link ? f("link-err") : f("link-help")}
        />
        <p id={f("link-help")} className={styles.help}>
          Set the folder to “anyone with the link” so SpotMe can read it.
        </p>
        {errors.link && (
          <p id={f("link-err")} className={styles.err}>
            {errors.link}
          </p>
        )}
      </div>
      <div className={styles.field}>
        <label htmlFor={f("days")}>Expires in (days)</label>
        <input
          id={f("days")}
          className={styles.input}
          value={days}
          onChange={(e) => setDays(e.target.value)}
          type="number"
          inputMode="numeric"
          min={1}
          max={365}
          step={1}
          required
          aria-invalid={!!errors.days}
          aria-describedby={errors.days ? f("days-err") : f("days-help")}
        />
        <p id={f("days-help")} className={styles.help}>
          Photos and the QR link are removed after this many days.
        </p>
        {errors.days && (
          <p id={f("days-err")} className={styles.err}>
            {errors.days}
          </p>
        )}
      </div>
      {error && (
        <p className={styles.formErr} role="alert">
          {error}
        </p>
      )}
      <button type="submit" className="btn btn-primary" disabled={busy}>
        {busy ? "Creating…" : "Create event and import"}
      </button>
    </form>
  );
}
