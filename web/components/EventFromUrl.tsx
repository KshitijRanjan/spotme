"use client";

import { useEffect, useState } from "react";
import EventNotFound from "./EventNotFound";
import EventView from "./EventView";

const PLACEHOLDER_SLUG = "_event"; // the single prerendered shell, never a real event

function slugFromPath(pathname: string): string {
  const m = pathname.match(/^\/e\/([^/]+)/);
  if (!m) return "";
  try {
    const slug = decodeURIComponent(m[1]);
    return slug === PLACEHOLDER_SLUG ? "" : slug;
  } catch {
    return ""; // malformed escape such as %E0%A4%A
  }
}

/** Reads the event slug from the browser URL (the static export has one shell for all slugs). */
export default function EventFromUrl() {
  const [slug, setSlug] = useState<string | null>(null);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- slug only exists in the browser URL
    setSlug(slugFromPath(window.location.pathname));
  }, []);
  if (slug === null) return <p role="status">Loading…</p>;
  if (slug === "") return <EventNotFound />;
  return <EventView slug={slug} />;
}
