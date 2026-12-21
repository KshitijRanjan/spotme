import type { AdminErrorCode } from "@/lib/adminApi";

const ACCESS = "Admin access isn't set up correctly. Check the Cloudflare Access settings.";
const START = "Could not start the import. Try again in a minute.";

/** Friendly inline copy for every admin API error code. */
export const ADMIN_ERROR_COPY: Record<AdminErrorCode, string> = {
  bad_drive_link: "That doesn't look like a Google Drive folder link.",
  import_running: "An import is already running for this event.",
  expired: "This event has ended.",
  no_drive_folder: "This event has no Drive folder set.",
  job_start_failed: START,
  job_runner_not_configured: START,
  forbidden: ACCESS,
  unauthorized: ACCESS,
  admin_not_configured: ACCESS,
  storage_delete_failed: "Could not delete the photos. Nothing was removed; try again.",
  storage_not_configured: "Could not delete the photos. Nothing was removed; try again.",
  invalid_request: "Please check the form values.",
  not_found: "That event no longer exists.",
  unavailable: "Can't reach the server. Check your connection.",
};

export function errorCopy(code: AdminErrorCode): string {
  return ADMIN_ERROR_COPY[code] ?? ADMIN_ERROR_COPY.unavailable;
}
