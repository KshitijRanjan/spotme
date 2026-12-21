import EventFromUrl from "@/components/EventFromUrl";

// Static export: only one HTML shell (/e/_event) is generated. The hosting
// layer rewrites every /e/* URL to it (public/_redirects, scripts/serve-export.mjs),
// and the client component reads the real slug from the browser URL.
export function generateStaticParams() {
  return [{ slug: "_event" }];
}

export default function EventPage() {
  return <EventFromUrl />;
}
