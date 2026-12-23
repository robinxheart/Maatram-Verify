import type { StatusHistoryEntry } from "../lib/api";
import { formatDate, statusLabel } from "../lib/query";
import { SectionCard, StatusBadge } from "./ui";

function AdminActor({ entry }: { entry: StatusHistoryEntry }) {
  const system = !entry.changed_by || entry.changed_by === "system";
  const role =
    entry.role_label && entry.role_label !== "system"
      ? ` · ${entry.role_label.replaceAll("_", " ")}`
      : "";
  return (
    <p className="mt-1 text-[11px] text-muted">
      {system ? "System" : `User ${entry.changed_by}`}
      {role}
    </p>
  );
}

export function StatusTimeline({
  items,
  admin,
}: {
  items: StatusHistoryEntry[];
  admin?: boolean;
}) {
  return (
    <SectionCard title="Status timeline" bodyClassName="p-0">
      {items.length === 0 ? (
        <p className="px-5 py-4 text-[12.5px] text-muted">
          No status changes have been recorded yet.
        </p>
      ) : (
        <ol className="divide-y divide-line">
          {items.map((entry, index) => {
            const reason = admin ? entry.reason : entry.public_reason;
            return (
              <li
                key={`${entry.created_at}-${entry.status}-${index}`}
                className="flex flex-wrap items-start justify-between gap-x-5 gap-y-2 px-5 py-3.5"
              >
                <div className="min-w-0 max-w-[62ch]">
                  <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                    <StatusBadge value={entry.status} />
                    {admin && entry.from_status ? (
                      <span className="text-[11px] text-muted">
                        from {statusLabel(entry.from_status)}
                      </span>
                    ) : null}
                  </div>
                  {reason ? (
                    <p className="mt-1.5 text-[12.5px] leading-relaxed text-ink-soft">
                      {reason}
                    </p>
                  ) : null}
                  {admin ? <AdminActor entry={entry} /> : null}
                </div>
                <time
                  className="mono shrink-0 text-[11px] text-muted"
                  dateTime={entry.created_at}
                >
                  {formatDate(entry.created_at, true)}
                </time>
              </li>
            );
          })}
        </ol>
      )}
    </SectionCard>
  );
}
