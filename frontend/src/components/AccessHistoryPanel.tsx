import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Eye } from "lucide-react";
import { api, ApiError } from "../lib/api";
import type { AdminAccessEvent, StudentAccessEvent } from "../lib/api";
import { accessActionLabel } from "../lib/access";
import { formatDate } from "../lib/query";
import { Alert, EmptyState, SectionCard, Skeleton } from "./ui";

function StudentAccessTable({ items }: { items: StudentAccessEvent[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="data-table">
        <thead>
          <tr>
            <th scope="col">When</th>
            <th scope="col">Action</th>
            <th scope="col">Accessed by</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item, index) => (
            <tr key={`${item.created_at}-${item.action}-${index}`}>
              <td className="mono whitespace-nowrap text-[11.5px] text-muted">
                {formatDate(item.created_at, true)}
              </td>
              <td className="text-[12px] font-medium">{accessActionLabel(item.action)}</td>
              <td className="text-[12px] text-ink-soft">{item.role_label}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function AdminAccessTable({
  items,
  showApplication = false,
}: {
  items: AdminAccessEvent[];
  showApplication?: boolean;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="data-table">
        <thead>
          <tr>
            <th scope="col">When</th>
            <th scope="col">Action</th>
            <th scope="col">Actor</th>
            <th scope="col">Document</th>
            {showApplication ? <th scope="col">Application</th> : null}
            <th scope="col">Filename</th>
            <th scope="col">IP address</th>
            <th scope="col">User agent</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.id}>
              <td className="mono whitespace-nowrap text-[11.5px] text-muted">
                {formatDate(item.created_at, true)}
              </td>
              <td>
                <span
                  className={
                    item.action === "denied"
                      ? "block text-[12px] font-medium text-fail"
                      : "block text-[12px] font-medium"
                  }
                >
                  {accessActionLabel(item.action)}
                </span>
                <span className="mono mt-0.5 block text-[10px] text-muted">{item.action}</span>
              </td>
              <td className="max-w-[230px] text-[12px]">
                <span className="block font-medium">{item.user_name ?? "Anonymous"}</span>
                <span className="mt-0.5 block break-words text-[10.5px] text-muted">
                  {[
                    item.user_email,
                    item.user_role,
                    item.user_id != null ? `#${item.user_id}` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ") || "No actor details"}
                </span>
              </td>
              <td className="mono whitespace-nowrap text-[11.5px] text-muted">
                {item.document_id != null ? `#${item.document_id}` : "—"}
              </td>
              {showApplication ? (
                <td className="mono whitespace-nowrap text-[11.5px] text-muted">
                  {item.application_id != null ? (
                    <Link
                      to={`/admin/applications/${item.application_id}`}
                      className="underline decoration-line-strong underline-offset-2 hover:text-ink"
                    >
                      #{item.application_id}
                    </Link>
                  ) : (
                    "—"
                  )}
                </td>
              ) : null}
              <td
                className="max-w-[180px] truncate text-[11.5px] text-ink-soft"
                title={item.filename ?? undefined}
              >
                {item.filename ?? "—"}
              </td>
              <td className="mono whitespace-nowrap text-[11px] text-muted">
                {item.ip ?? "—"}
              </td>
              <td
                className="max-w-[220px] truncate text-[11px] text-muted"
                title={item.user_agent ?? undefined}
              >
                {item.user_agent ?? "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function AccessHistoryPanel({
  applicationId,
  admin,
}: {
  applicationId: number;
  admin?: boolean;
}) {
  const isAdmin = Boolean(admin);
  const query = useQuery({
    queryKey: ["document-access", applicationId, isAdmin ? "admin" : "student"],
    queryFn: () => api.applicationDocumentAccess(applicationId),
  });
  const error = query.error
    ? query.error instanceof ApiError
      ? query.error.detail
      : "The access history could not be loaded."
    : null;
  const data = query.data;
  const rawItems = data?.items ?? [];
  const adminItems = isAdmin ? (rawItems as AdminAccessEvent[]) : [];
  const studentItems = isAdmin ? [] : (rawItems as StudentAccessEvent[]);
  const total = data?.total ?? 0;

  return (
    <SectionCard
      title="Document access history"
      aside={
        <span className="mono text-[11px] text-muted">
          {total} {total === 1 ? "entry" : "entries"}
        </span>
      }
      bodyClassName="p-0"
    >
      <div className="border-b border-line bg-paper-deep/35 px-5 py-2.5 text-[11.5px] leading-relaxed text-muted">
        {isAdmin
          ? "Full record for this application, including denied attempts, reviewer identities, IP addresses and user agents."
          : "Authorised access to your documents and application. Only the action, time and who accessed it are shown."}
      </div>

      {query.isLoading ? (
        <div className="grid gap-3 p-5">
          <Skeleton className="h-9 w-full" />
          <Skeleton className="h-9 w-[80%]" />
          <Skeleton className="h-9 w-[65%]" />
        </div>
      ) : error ? (
        <div className="p-5">
          <Alert tone="error" title="Access history could not be loaded">
            {error}
          </Alert>
        </div>
      ) : rawItems.length === 0 ? (
        <EmptyState icon={<Eye size={19} aria-hidden="true" />} title="No access recorded yet">
          {isAdmin
            ? "Previews, views, downloads, corrections and denied attempts for this application will appear here."
            : "Times when you or a Maatram reviewer view or act on your documents will appear here."}
        </EmptyState>
      ) : isAdmin ? (
        <AdminAccessTable items={adminItems} />
      ) : (
        <StudentAccessTable items={studentItems} />
      )}
    </SectionCard>
  );
}
