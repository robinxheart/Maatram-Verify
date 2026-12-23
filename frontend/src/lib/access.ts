export const ACCESS_ACTION_LABELS: Record<string, string> = {
  preview: "Previewed",
  view: "Viewed",
  download: "Downloaded",
  replace: "Replaced",
  "correct-value": "Corrected a value",
  delete: "Deleted",
  denied: "Denied attempt",
};

export const ACCESS_ACTION_OPTIONS = Object.keys(ACCESS_ACTION_LABELS);

export function accessActionLabel(action: string): string {
  return ACCESS_ACTION_LABELS[action] ?? action.replaceAll("_", " ");
}
