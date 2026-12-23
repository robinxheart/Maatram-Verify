import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { clsx } from "clsx";
import { BellRing, Check, Save, UserRound } from "lucide-react";
import { AppShell } from "../components/AppShell";
import {
  Alert,
  Button,
  Field,
  PageHeader,
  SectionCard,
  Skeleton,
} from "../components/ui";
import { api, ApiError } from "../lib/api";
import type {
  NotificationPreferences,
  NotificationPreferencesInput,
} from "../lib/api";
import { useAuth } from "../lib/auth";
import { formatDate } from "../lib/query";

function Toggle({
  id,
  checked,
  onChange,
  label,
}: {
  id: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
}) {
  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      onClick={() => onChange(!checked)}
      className={clsx(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-[2px] border transition-colors duration-150",
        checked
          ? "border-accent bg-accent"
          : "border-line-strong bg-paper-deep",
      )}
    >
      <span
        className={clsx(
          "block h-3.5 w-3.5 rounded-[1px] bg-raised transition-transform duration-150",
          checked ? "translate-x-[17px]" : "translate-x-[2px]",
        )}
        aria-hidden="true"
      />
    </button>
  );
}

interface PreferencesFormState {
  email_enabled: boolean;
  sms_enabled: boolean;
  whatsapp_enabled: boolean;
  email: string;
  phone: string;
  whatsapp: string;
  confirmed: boolean;
}

function formFromPreferences(prefs: NotificationPreferences): PreferencesFormState {
  return {
    email_enabled: prefs.email_enabled,
    sms_enabled: prefs.sms_enabled,
    whatsapp_enabled: prefs.whatsapp_enabled,
    email: prefs.email ?? "",
    phone: prefs.phone ?? "",
    whatsapp: prefs.whatsapp ?? "",
    confirmed: prefs.contacts_confirmed,
  };
}

function PreferencesForm({ prefs }: { prefs: NotificationPreferences }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState<PreferencesFormState>(() =>
    formFromPreferences(prefs),
  );
  const [saved, setSaved] = useState(false);

  const mutation = useMutation({
    mutationFn: (payload: NotificationPreferencesInput) =>
      api.updateNotificationPreferences(payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(["notification-preferences"], updated);
      setForm(formFromPreferences(updated));
      setSaved(true);
    },
  });

  const error =
    mutation.error instanceof ApiError
      ? mutation.error.message
      : mutation.error
        ? "Something went wrong. Try again."
        : null;

  function edit(patch: Partial<PreferencesFormState>, clearConfirmation = false) {
    setSaved(false);
    if (!mutation.isPending) mutation.reset();
    setForm((current) => ({
      ...current,
      ...patch,
      ...(clearConfirmation ? { confirmed: false } : {}),
    }));
  }

  function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaved(false);
    mutation.mutate({
      email_enabled: form.email_enabled,
      sms_enabled: form.sms_enabled,
      whatsapp_enabled: form.whatsapp_enabled,
      email: form.email.trim() || null,
      phone: form.phone.trim() || null,
      whatsapp: form.whatsapp.trim() || null,
      confirm_contacts: form.confirmed,
    });
  }

  return (
    <SectionCard
      title="Notification preferences"
      aside={
        <span className="inline-flex items-center gap-1.5 text-[11px] text-muted">
          <BellRing size={13} aria-hidden="true" />
          In-app always on
        </span>
      }
    >
      <form onSubmit={submit} className="grid gap-5">
        <Alert tone="info">
          In-app notifications always appear in Maatram Verify. Email, SMS and
          WhatsApp are only used when the platform has those channels configured
          and your contact details are confirmed.
        </Alert>

        {saved ? (
          <Alert tone="success" title="Notification preferences saved">
            Your choices apply to future notifications.
          </Alert>
        ) : null}
        {error ? (
          <Alert tone="error" title="Preferences were not saved">
            {error}
          </Alert>
        ) : null}

        <div className="grid gap-4">
          <div className="grid gap-2.5 rounded-[2px] border border-line bg-surface p-4">
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="text-[13px] font-medium text-ink">Email</p>
                <p className="mt-0.5 text-[11.5px] leading-relaxed text-muted">
                  Send application updates to your email address.
                </p>
              </div>
              <Toggle
                id="pref-email-enabled"
                checked={form.email_enabled}
                onChange={(checked) => edit({ email_enabled: checked })}
                label="Enable email notifications"
              />
            </div>
            <Field label="Email address" htmlFor="pref-email">
              <input
                id="pref-email"
                type="email"
                className="input"
                autoComplete="email"
                value={form.email}
                onChange={(event) =>
                  edit({ email: event.target.value }, true)
                }
                placeholder="you@example.com"
              />
            </Field>
          </div>

          <div className="grid gap-2.5 rounded-[2px] border border-line bg-surface p-4">
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="text-[13px] font-medium text-ink">SMS</p>
                <p className="mt-0.5 text-[11.5px] leading-relaxed text-muted">
                  Send short updates by text message.
                </p>
              </div>
              <Toggle
                id="pref-sms-enabled"
                checked={form.sms_enabled}
                onChange={(checked) => edit({ sms_enabled: checked })}
                label="Enable SMS notifications"
              />
            </div>
            <Field
              label="Phone number"
              htmlFor="pref-phone"
              hint="Include the country code if you are outside India."
            >
              <input
                id="pref-phone"
                type="tel"
                className="input"
                autoComplete="tel"
                value={form.phone}
                onChange={(event) =>
                  edit({ phone: event.target.value }, true)
                }
                placeholder="+91 98765 43210"
              />
            </Field>
          </div>

          <div className="grid gap-2.5 rounded-[2px] border border-line bg-surface p-4">
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="text-[13px] font-medium text-ink">WhatsApp</p>
                <p className="mt-0.5 text-[11.5px] leading-relaxed text-muted">
                  Send application updates on WhatsApp.
                </p>
              </div>
              <Toggle
                id="pref-whatsapp-enabled"
                checked={form.whatsapp_enabled}
                onChange={(checked) => edit({ whatsapp_enabled: checked })}
                label="Enable WhatsApp notifications"
              />
            </div>
            <Field
              label="WhatsApp number"
              htmlFor="pref-whatsapp"
              hint="Include the country code if you are outside India."
            >
              <input
                id="pref-whatsapp"
                type="tel"
                className="input"
                autoComplete="tel"
                value={form.whatsapp}
                onChange={(event) =>
                  edit({ whatsapp: event.target.value }, true)
                }
                placeholder="+91 98765 43210"
              />
            </Field>
          </div>
        </div>

        <label className="flex cursor-pointer items-start gap-2.5 rounded-[2px] border border-line bg-paper-deep/35 p-4 text-[12.5px]">
          <input
            type="checkbox"
            className="checkbox mt-0.5"
            checked={form.confirmed}
            onChange={(event) => edit({ confirmed: event.target.checked })}
          />
          <span>
            <span className="block font-medium text-ink">
              Confirm these contact details are mine
            </span>
            <span className="mt-0.5 block text-[11.5px] leading-relaxed text-muted">
              External channels can only be enabled after your contacts are
              confirmed. Changing a contact clears confirmation until you
              confirm again.
            </span>
            {prefs.contacts_confirmed && prefs.contacts_confirmed_at ? (
              <span className="mt-1 flex items-center gap-1 text-[11px] text-pass">
                <Check size={12} aria-hidden="true" />
                Confirmed {formatDate(prefs.contacts_confirmed_at, true)}
              </span>
            ) : (
              <span className="mt-1 block text-[11px] text-muted">
                Not confirmed yet
              </span>
            )}
          </span>
        </label>

        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" size="sm" busy={mutation.isPending}>
            <Save size={14} aria-hidden="true" />
            Save preferences
          </Button>
          <span className="text-[11px] text-muted">
            Changes apply to future notifications only.
          </span>
        </div>
      </form>
    </SectionCard>
  );
}

function NotificationPreferencesSection() {
  const query = useQuery({
    queryKey: ["notification-preferences"],
    queryFn: api.notificationPreferences,
  });

  if (query.isLoading) {
    return (
      <SectionCard title="Notification preferences">
        <div className="grid gap-3">
          <Skeleton className="h-12 w-full" />
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-24 w-[85%]" />
        </div>
      </SectionCard>
    );
  }

  if (query.isError || !query.data) {
    const message =
      query.error instanceof ApiError
        ? query.error.message
        : "Notification preferences could not be loaded.";
    return (
      <SectionCard title="Notification preferences">
        <Alert tone="error" title="Notification preferences could not be loaded">
          {message}
        </Alert>
      </SectionCard>
    );
  }

  return <PreferencesForm prefs={query.data} />;
}

export function ProfilePage() {
  const { user } = useAuth();
  if (!user) return null;

  const isAdmin = user.role === "admin";

  return (
    <AppShell>
      <PageHeader
        title="Profile"
        description="Your account details and, for applicants, notification delivery preferences."
      />

      <div className="grid max-w-[900px] gap-6">
        <SectionCard title="Account">
          <dl className="grid gap-3 text-[13px] sm:grid-cols-2">
            <div>
              <dt className="text-muted">Full name</dt>
              <dd className="mt-0.5 font-medium text-ink">{user.full_name}</dd>
            </div>
            <div>
              <dt className="text-muted">Email</dt>
              <dd className="mt-0.5 break-words text-ink">{user.email}</dd>
            </div>
            <div>
              <dt className="text-muted">Role</dt>
              <dd className="mt-0.5 flex items-center gap-1.5 text-ink">
                <UserRound size={13} aria-hidden="true" />
                {isAdmin ? "Reviewer" : "Applicant"}
              </dd>
            </div>
            <div>
              <dt className="text-muted">Member since</dt>
              <dd className="mt-0.5 text-ink">
                {formatDate(user.created_at)}
              </dd>
            </div>
          </dl>
        </SectionCard>

        {isAdmin ? null : <NotificationPreferencesSection />}
      </div>
    </AppShell>
  );
}
