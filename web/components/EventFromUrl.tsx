"use client";

import { useEffect, useState } from "react";
import EventView from "./EventView";

/** Reads the event slug from the browser URL (the static export has one shell for all slugs). */
export default function EventFromUrl() {
  const [slug, setSlug] = useState<string | null>(null);
  useEffect(() => {
    const m = window.location.pathname.match(/^\/e\/([^/]+)/);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- slug only exists in the browser URL
    setSlug(m ? decodeURIComponent(m[1]) : "");
  }, []);
  if (slug === null) return <p role="status">Loading…</p>;
  return <EventView slug={slug} />;
}
