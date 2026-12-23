import { useState } from "react";
import type { FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { Eye, Search } from "lucide-react";
import { AppShell } from "../../components/AppShell";
import { AdminAccessTable } from "../../components/AccessHistoryPanel";
import {
  Alert,
  Button,
  EmptyState,
  PageHeader,
  SectionCard,
  Skeleton,
} from "../../components/ui";
import { ACCESS_ACTION_OPTIONS, accessActionLabel } from "../../lib/access";
import { api, ApiError } from "../../lib/api";

const PAGE_SIZE = 20;

interface Filters {
  user: string;
  documentId: string;
  applicationId: string;
  action: string;
  dateFrom: string;
  dateTo: string;
}

const EMPTY_FILTERS: Filters = {
  user: "",
  documentId: "",
  applicationId: "",
  action: "",
  dateFrom: "",
  dateTo: "",
};

function validateFilters(filters: Filters): string | null {
  for (const [value, label] of [
    [filters.documentId, "Document ID"],
    [filters.applicationId, "Application ID"],
  ] as const) {
    if (value && !/^\d+$/.test(value)) return `${label} must be a whole number.`;
    if (value && Number(value) < 1) return `${label} must be at least 1.`;
  }
  if (filters.dateFrom && filters.dateTo && filters.dateFrom > filters.dateTo) {
    return "Start date must be on or before end date.";
  }
  return null;
}

function parseId(value: string): number | undefined {
  return value ? Number(value) : undefined;
}

export function DocumentAccessPage() {
  const [draft, setDraft] = useState<Filters>(EMPTY_FILTERS);
  const [applied, setApplied] = useState<Filters>(EMPTY_FILTERS);
  const [page, setPage] = useState(1);
  const [formError, setFormError] = useState<string | null>(null);

  const query = useQuery({
    queryKey: ["admin", "document-access", applied, page],
    queryFn: () =>
      api.adminDocumentAccess({
        user: applied.user || undefined,
        document_id: parseId(applied.documentId),
        application_id: parseId(applied.applicationId),
        action: applied.action || undefined,
        date_from: applied.dateFrom || undefined,
        date_to: applied.dateTo || undefined,
        page,
        page_size: PAGE_SIZE,
      }),
  });

  const data = query.data;
  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const pageSize = data?.page_size ?? PAGE_SIZE;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const from = total === 0 ? 0 : (page - 1) * pageSize + 1;
  const to = Math.min(page * pageSize, total);
  const hasFilters = Object.values(applied).some(Boolean);
  const error = query.error
    ? query.error instanceof ApiError
      ? query.error.detail
      : "The document access history could not be loaded."
    : null;

  function update(key: keyof Filters, value: string) {
    setDraft((current) => ({ ...current, [key]: value }));
    setFormError(null);
  }

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleaned: Filters = {
      user: draft.user.trim(),
      documentId: draft.documentId.trim(),
      applicationId: draft.applicationId.trim(),
      action: draft.action,
      dateFrom: draft.dateFrom,
      dateTo: draft.dateTo,
    };
    const problem = validateFilters(cleaned);
    if (problem) {
      setFormError(problem);
      return;
    }
    setFormError(null);
    setApplied(cleaned);
    setPage(1);
  }

  function clearFilters() {
    setDraft(EMPTY_FILTERS);
    setApplied(EMPTY_FILTERS);
    setPage(1);
    setFormError(null);
  }

  return (
    <AppShell>
      <PageHeader
        title="Document access"
        description="Every preview, view, download, replacement, correction, deletion and denied attempt on stored documents, across all applications."
      />

      <div className="grid gap-5">
        <form className="card p-4" onSubmit={applyFilters}>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <div className="field">
              <label className="field-label" htmlFor="access-user">
                User
              </label>
              <div className="relative">
                <Search
                  size={14}
                  className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted"
                  aria-hidden="true"
                />
                <input
                  id="access-user"
                  className="input pl-9"
                  placeholder="Name, email or ID"
                  value={draft.user}
                  onChange={(event) => update("user", event.target.value)}
                />
              </div>
            </div>

            <div className="field">
              <label className="field-label" htmlFor="access-action">
                Action
              </label>
              <select
                id="access-action"
                className="select"
                value={draft.action}
                onChange={(event) => update("action", event.target.value)}
              >
                <option value="">All actions</option>
                {ACCESS_ACTION_OPTIONS.map((action) => (
                  <option key={action} value={action}>
                    {accessActionLabel(action)}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label className="field-label" htmlFor="access-document-id">
                Document ID
              </label>
              <input
                id="access-document-id"
                className="input"
                inputMode="numeric"
                placeholder="Any"
                value={draft.documentId}
                onChange={(event) => update("documentId", event.target.value)}
              />
            </div>

            <div className="field">
              <label className="field-label" htmlFor="access-application-id">
                Application ID
              </label>
              <input
                id="access-application-id"
                className="input"
                inputMode="numeric"
                placeholder="Any"
                value={draft.applicationId}
                onChange={(event) => update("applicationId", event.target.value)}
              />
            </div>

            <div className="field">
              <label className="field-label" htmlFor="access-date-from">
                From date
              </label>
              <input
                id="access-date-from"
                className="input"
                type="date"
                value={draft.dateFrom}
                onChange={(event) => update("dateFrom", event.target.value)}
              />
            </div>

            <div className="field">
              <label className="field-label" htmlFor="access-date-to">
                To date
              </label>
              <input
                id="access-date-to"
                className="input"
                type="date"
                value={draft.dateTo}
                onChange={(event) => update("dateTo", event.target.value)}
              />
            </div>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button type="submit" variant="secondary">
              Apply filters
            </Button>
            {hasFilters || Object.values(draft).some(Boolean) ? (
              <button type="button" className="btn btn-ghost" onClick={clearFilters}>
                Clear
              </button>
            ) : null}
            {formError ? (
              <p role="alert" className="text-[11.5px] text-fail">
                {formError}
              </p>
            ) : null}
          </div>
        </form>

        <SectionCard
          title="Access log"
          aside={
            <span className="mono text-[11px] text-muted">
              {query.isLoading
                ? "Loading"
                : `${total} ${total === 1 ? "entry" : "entries"}`}
            </span>
          }
          bodyClassName="p-0"
        >
          {query.isLoading ? (
            <div className="grid gap-3 p-5">
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-9 w-[75%]" />
            </div>
          ) : error ? (
            <div className="p-5">
              <Alert tone="error" title="Access history could not be loaded">
                {error}
              </Alert>
            </div>
          ) : items.length === 0 ? (
            <EmptyState
              icon={<Eye size={19} aria-hidden="true" />}
              title={hasFilters ? "No entries match these filters" : "No document access recorded"}
              action={
                hasFilters ? (
                  <Button variant="secondary" size="sm" onClick={clearFilters}>
                    Clear filters
                  </Button>
                ) : undefined
              }
            >
              {hasFilters
                ? "Try a wider date range or clear one of the filters."
                : "Previews, views, downloads, corrections and denied attempts will appear here as they happen."}
            </EmptyState>
          ) : (
            <>
              <AdminAccessTable items={items} showApplication />
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-3">
                <p className="text-[11.5px] text-muted">
                  Showing {from}–{to} of {total}
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="mono text-[11px] text-muted">
                    Page {page} of {totalPages}
                  </span>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={page <= 1 || query.isFetching}
                    onClick={() => setPage((current) => Math.max(1, current - 1))}
                  >
                    Previous
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={page >= totalPages || query.isFetching}
                    onClick={() => setPage((current) => current + 1)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            </>
          )}
        </SectionCard>
      </div>
    </AppShell>
  );
}
