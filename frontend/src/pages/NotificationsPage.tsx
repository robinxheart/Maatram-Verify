import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Bell, Check, CheckCheck } from "lucide-react";
import { clsx } from "clsx";
import { AppShell } from "../components/AppShell";
import {
  Alert,
  Button,
  EmptyState,
  PageHeader,
  SectionCard,
  Skeleton,
} from "../components/ui";
import { api, ApiError } from "../lib/api";
import type { NotificationItem } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useLanguage } from "../lib/language";
import type { Language } from "../lib/language";
import { formatDate } from "../lib/query";

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

function itemTitle(item: NotificationItem, language: Language): string {
  if (language === "ta") return item.title_ta || item.title_en;
  return item.title_en || item.title_ta;
}

function itemMessage(item: NotificationItem, language: Language): string {
  if (language === "ta") return item.message_ta || item.message_en;
  return item.message_en || item.message_ta;
}

function LanguageToggle({
  language,
  onChange,
}: {
  language: Language;
  onChange: (next: Language) => void;
}) {
  return (
    <div
      className="inline-flex items-center gap-1 rounded-[2px] border border-line p-0.5"
      role="group"
      aria-label="Notification language"
    >
      <button
        type="button"
        className={clsx(
          "h-7 rounded-[2px] px-2.5 text-[12px] font-medium transition-colors duration-150",
          language === "en"
            ? "bg-ink text-paper"
            : "text-ink-soft hover:bg-paper-deep hover:text-ink",
        )}
        aria-pressed={language === "en"}
        onClick={() => onChange("en")}
      >
        English
      </button>
      <button
        type="button"
        className={clsx(
          "h-7 rounded-[2px] px-2.5 text-[12px] font-medium transition-colors duration-150",
          language === "ta"
            ? "bg-ink text-paper"
            : "text-ink-soft hover:bg-paper-deep hover:text-ink",
        )}
        aria-pressed={language === "ta"}
        lang="ta"
        onClick={() => onChange("ta")}
      >
        தமிழ்
      </button>
    </div>
  );
}

export function NotificationsPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const queryClient = useQueryClient();
  const [language, setLanguage] = useLanguage();

  const notifications = useQuery({
    queryKey: ["notifications", "list"],
    queryFn: () => api.notifications({ page_size: 100 }),
  });

  const markOne = useMutation({
    mutationFn: (id: number) => api.markNotificationRead(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const markAll = useMutation({
    mutationFn: () => api.markAllNotificationsRead(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });

  const items = notifications.data?.items ?? [];
  const total = notifications.data?.total ?? 0;
  const unread = notifications.data?.unread ?? 0;
  const busy = markOne.isPending || markAll.isPending;
  const actionError = markAll.error ?? markOne.error;
  const loadError = notifications.error;

  return (
    <AppShell>
      <PageHeader
        title="Notifications"
        description={
          isAdmin
            ? "Outcomes and status changes across applications, in the language you choose."
            : "Updates about your application and status changes, in the language you choose."
        }
        actions={
          <>
            <LanguageToggle language={language} onChange={setLanguage} />
            <Button
              type="button"
              variant="secondary"
              size="sm"
              busy={markAll.isPending}
              disabled={unread === 0 || busy}
              onClick={() => {
                markOne.reset();
                markAll.mutate();
              }}
            >
              <CheckCheck size={14} aria-hidden="true" />
              Mark all read
            </Button>
          </>
        }
      />

      {actionError ? (
        <div className="mb-5">
          <Alert tone="error" title="The notification could not be updated">
            {errorMessage(actionError, "Something went wrong. Try again.")}
          </Alert>
        </div>
      ) : null}

      <SectionCard
        title="All notifications"
        aside={
          <span className="mono text-[11px] text-muted">
            {unread} unread · {total} total
          </span>
        }
        bodyClassName="p-0"
      >
        {notifications.isLoading ? (
          <div className="grid gap-3 p-5">
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-16 w-[88%]" />
            <Skeleton className="h-16 w-[70%]" />
          </div>
        ) : loadError ? (
          <div className="p-5">
            <Alert tone="error" title="Notifications could not be loaded">
              {errorMessage(loadError, "Something went wrong. Try again.")}
            </Alert>
          </div>
        ) : items.length === 0 ? (
          <EmptyState
            icon={<Bell size={19} aria-hidden="true" />}
            title="No notifications yet"
          >
            {isAdmin
              ? "Status changes and review outcomes will appear here."
              : "Updates about your application and its checks will appear here."}
          </EmptyState>
        ) : (
          <>
            <ul className="divide-y divide-line">
              {items.map((item) => {
                const title = itemTitle(item, language);
                const message = itemMessage(item, language);
                const applicationLink =
                  item.application_id != null
                    ? isAdmin
                      ? `/admin/applications/${item.application_id}`
                      : `/applications/${item.application_id}`
                    : null;
                return (
                  <li
                    key={item.id}
                    className={clsx(
                      "flex flex-wrap items-start justify-between gap-x-5 gap-y-3 px-5 py-4",
                      !item.is_read && "bg-paper-deep/30",
                    )}
                  >
                    <div className="min-w-0 max-w-[64ch]">
                      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                        {!item.is_read ? (
                          <span
                            className="h-[7px] w-[7px] flex-none rounded-[1px] bg-accent"
                            role="img"
                            aria-label="Unread"
                          />
                        ) : null}
                        <h3
                          className={clsx(
                            "text-[13.5px] leading-snug",
                            item.is_read
                              ? "font-medium text-ink-soft"
                              : "font-semibold text-ink",
                          )}
                          lang={language}
                        >
                          {title}
                        </h3>
                      </div>
                      <p
                        className="mt-1.5 text-[12.5px] leading-relaxed text-ink-soft"
                        lang={language}
                      >
                        {message}
                      </p>
                      <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
                        <time
                          className="mono text-[11px]"
                          dateTime={item.created_at}
                        >
                          {formatDate(item.created_at, true)}
                        </time>
                        {applicationLink ? (
                          <Link
                            to={applicationLink}
                            className="underline decoration-line-strong underline-offset-2 transition-colors duration-150 hover:text-ink"
                          >
                            Open application
                          </Link>
                        ) : null}
                      </p>
                    </div>
                    {item.is_read ? (
                      <span className="pt-1 text-[11px] text-muted">Read</span>
                    ) : (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        busy={markOne.isPending && markOne.variables === item.id}
                        disabled={busy}
                        onClick={() => {
                          markAll.reset();
                          markOne.mutate(item.id);
                        }}
                      >
                        <Check size={13} aria-hidden="true" />
                        Mark read
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
            {total > items.length ? (
              <p className="border-t border-line px-5 py-3 text-[11.5px] text-muted">
                Showing the latest {items.length} of {total} notifications.
              </p>
            ) : null}
          </>
        )}
      </SectionCard>
    </AppShell>
  );
}
