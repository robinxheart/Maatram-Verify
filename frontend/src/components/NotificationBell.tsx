import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Bell } from "lucide-react";
import { api } from "../lib/api";

export function NotificationBell() {
  const unread = useQuery({
    queryKey: ["notifications", "unread"],
    queryFn: api.notificationUnreadCount,
    refetchInterval: 30_000,
  });
  const count = unread.data?.unread ?? 0;

  return (
    <Link
      to="/notifications"
      className="relative grid h-9 w-9 place-items-center rounded-[2px] text-ink-soft transition-colors duration-150 hover:bg-paper-deep hover:text-ink"
      aria-label={count > 0 ? `Notifications, ${count} unread` : "Notifications"}
      title="Notifications"
    >
      <Bell size={18} aria-hidden="true" />
      {count > 0 ? (
        <span
          className="absolute right-0 top-0.5 grid h-4 min-w-4 place-items-center rounded-[2px] bg-accent px-1 font-mono text-[9px] font-semibold leading-none text-paper"
          aria-hidden="true"
        >
          {count > 99 ? "99+" : count}
        </span>
      ) : null}
    </Link>
  );
}
