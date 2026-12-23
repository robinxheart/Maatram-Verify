import { QueryClient } from "@tanstack/react-query";
import type { ApplicationStatus } from "./api";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export function formatDate(value: string | null | undefined, withTime = false): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    ...(withTime ? { hour: "2-digit", minute: "2-digit" } : {}),
  }).format(date);
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export const APPLICATION_STATUSES: ApplicationStatus[] = [
  "SUBMITTED",
  "PROCESSING",
  "VERIFIED",
  "APPROVED",
  "REJECTED",
  "CORRECTION REQUIRED",
  "REVERIFICATION PENDING",
  "PENDING ADMIN REVIEW",
  "APPEAL PENDING",
];

const LEGACY_STATUS_ALIASES: Record<string, ApplicationStatus> = {
  draft: "SUBMITTED",
  submitted: "SUBMITTED",
  processing: "PROCESSING",
  needs_review: "PENDING ADMIN REVIEW",
  verified: "VERIFIED",
  approved: "APPROVED",
  rejected: "REJECTED",
};

/**
 * Canonical status for a stored legacy value or a canonical value.
 * Non-application values (match, pass, open, ...) are returned unchanged.
 */
export function canonicalStatus(value: string): string {
  const cleaned = value.trim();
  const upper = cleaned.toUpperCase();
  if ((APPLICATION_STATUSES as string[]).includes(upper)) return upper;
  return LEGACY_STATUS_ALIASES[cleaned.toLowerCase()] ?? cleaned;
}

export const STATUS_LABELS: Record<string, string> = {
  SUBMITTED: "Submitted",
  PROCESSING: "Processing",
  VERIFIED: "Verified",
  APPROVED: "Approved",
  REJECTED: "Rejected",
  "CORRECTION REQUIRED": "Correction required",
  "REVERIFICATION PENDING": "Reverification pending",
  "PENDING ADMIN REVIEW": "Pending admin review",
  "APPEAL PENDING": "Appeal pending",
  match: "Match",
  mismatch: "Mismatch",
  not_available: "Not available",
  pass: "Pass",
  fail: "Fail",
  pending: "Pending",
  missing_upload: "Missing in upload",
  missing_entry: "Missing in entry",
  skipped: "Skipped",
  review: "Review",
  completed: "Completed",
  open: "Open",
  in_review: "In review",
};

/** Existing legacy CSS classes reused for canonical statuses. */
const STATUS_CLASS_ALIASES: Record<string, string> = {
  "PENDING ADMIN REVIEW": "needs_review",
  "CORRECTION REQUIRED": "needs_review",
  "REVERIFICATION PENDING": "processing",
  "APPEAL PENDING": "needs_review",
};

export function statusClass(value: string): string {
  const canonical = canonicalStatus(value);
  const mapped =
    STATUS_CLASS_ALIASES[canonical] ?? canonical.toLowerCase().replaceAll(" ", "_");
  return `status-${mapped}`;
}

export function statusLabel(value: string): string {
  const canonical = canonicalStatus(value);
  return STATUS_LABELS[canonical] ?? canonical.replaceAll("_", " ");
}
