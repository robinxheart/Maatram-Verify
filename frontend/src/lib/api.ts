const TOKEN_KEY = "maatram.token";

/**
 * Backend origin from VITE_API_URL, without a trailing slash and without
 * `/api` (each request below appends it). When the variable is unset — the
 * normal local development case — requests stay relative so the Vite proxy
 * forwards `/api` to http://127.0.0.1:8000.
 */
const API_ORIGIN = (import.meta.env.VITE_API_URL ?? "").replace(/\/+$/, "");
const API_BASE = `${API_ORIGIN}/api`;

export type Role = "student" | "admin";

export interface User {
  id: number;
  email: string;
  full_name: string;
  role: Role;
  created_at: string;
}

export interface Mark {
  id: number;
  subject: string;
  marks_obtained: number;
  max_marks: number | null;
  grade: string | null;
}

export interface EducationSummary {
  id: number;
  class_level: number;
  register_number: string;
  exam_year: number;
  board: string;
}

export interface EducationRecord extends EducationSummary {
  marks: Mark[];
}

export interface EducationRecordInput {
  register_number: string;
  exam_year: number;
  board: string;
  marks: { subject: string; marks_obtained: number; max_marks: number | null }[];
}

export type DocumentKind =
  | "marksheet_10"
  | "marksheet_11"
  | "marksheet_12"
  | "marksheet"
  | "aadhaar"
  | "income_certificate"
  | "community_certificate"
  | "first_graduate_certificate"
  | "photo"
  | "other";

export interface DocumentAuthenticityIndicator {
  name: string;
  triggered: boolean;
  strength: number;
  reliable: boolean;
  explanation: string;
  evidence?: Record<string, unknown>;
  weight: number;
  ignored: boolean;
  contribution: number;
}

export interface DocumentAuthenticity {
  score: number;
  band: string;
  indicators: Record<string, DocumentAuthenticityIndicator>;
  config_version: string;
  computed_at?: string | null;
}

export interface DocumentQrResultRecord {
  status: string;
  status_text: string;
  detected: boolean;
  fields: Record<string, unknown>;
  qr_last4: string | null;
  signature_status: string;
  signature_status_text: string;
  signature_verified: boolean;
  official_status: string;
  official_confirmed: boolean;
  config_version: string;
  checked_at?: string | null;
}

export interface DocumentMatch {
  document_id: number;
  match_type?: string;
  phash_distance?: number | null;
  other_document_id?: number;
  other_application_id?: number;
  other_application_reference?: string | null;
  reuse_kind?: string;
}

export interface DocumentRecord {
  id: number;
  kind: DocumentKind;
  kind_label: string;
  classification?: Record<string, unknown> | null;
  masked_aadhaar: string | null;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
  page_count: number;
  width: number | null;
  height: number | null;
  duplicate_of_id?: number | null;
  authenticity?: DocumentAuthenticity | null;
  qr_result?: DocumentQrResultRecord | null;
  duplicates?: DocumentMatch[];
  reuse?: DocumentMatch[];
  created_at: string;
}

export interface UploadResult {
  document: DocumentRecord;
  warnings: string[];
}

export interface Finding {
  id: number;
  category: string;
  field: string;
  subject_norm: string | null;
  result: string;
  entered_value: string | null;
  uploaded_value: string | null;
  measured_value: string | null;
  required_value: string | null;
  difference: number | null;
  detail: string | null;
  severity: string;
  confidence?: number | null;
  meta?: Record<string, unknown> | null;
}

export interface IdentityMatrixValue {
  source: string;
  kind: string;
  document_id: number | null;
  filename: string | null;
  value: string;
  status: string;
  similarity?: number | null;
}

export interface IdentityMatrixField {
  field: string;
  label: string;
  status: string;
  detail: string;
  values: IdentityMatrixValue[];
}

export interface IdentityMatrix {
  fields: IdentityMatrixField[];
  checked: number;
  mismatched: number;
}

export interface Run {
  id: number;
  status: string;
  overall: string | null;
  summary: Record<string, unknown>;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  findings: Finding[];
}

export type ApplicationStatus =
  | "SUBMITTED"
  | "PROCESSING"
  | "VERIFIED"
  | "APPROVED"
  | "REJECTED"
  | "CORRECTION REQUIRED"
  | "REVERIFICATION PENDING"
  | "PENDING ADMIN REVIEW"
  | "APPEAL PENDING";

export interface StatusHistoryEntry {
  status: ApplicationStatus;
  created_at: string;
  /** Student timeline: student-safe reason with the generic fallback applied. */
  public_reason?: string;
  /** Admin timeline only: internal reason. */
  reason?: string;
  /** Admin view only: previous canonical status (null on first record). */
  from_status?: ApplicationStatus | null;
  /** Admin view only: acting user id or "system". */
  changed_by?: string;
  /** Admin view only: actor role such as "student", "admin" or "system". */
  role_label?: string;
}

export interface Application {
  id: number;
  reference: string;
  applicant_name: string;
  date_of_birth: string;
  father_name: string;
  mother_name: string;
  phone: string;
  address: string;
  is_orphan: boolean;
  is_first_graduate: boolean;
  status: ApplicationStatus;
  created_at: string;
  submitted_at: string | null;
  classes: EducationSummary[];
}

export interface ExtractMark {
  id: number;
  document_id: number;
  subject_raw: string;
  subject_norm: string | null;
  marks_obtained: number | null;
  max_marks: number | null;
  grade: string | null;
  confidence?: number | null;
  page: number;
  corrected_subject: string | null;
  corrected_marks: number | null;
}

export interface ExtractedDocumentMark {
  id: number;
  subject: string;
  subject_raw: string;
  subject_norm: string | null;
  marks: number | null;
  marks_obtained: number | null;
  max_marks: number | null;
  grade: string | null;
  page: number;
  corrected_subject: string | null;
  corrected_marks: number | null;
  corrected: boolean;
  confidence?: number | null;
  bbox?: unknown;
}

export interface ExtractedDocument {
  document_id: number;
  kind: string;
  kind_label: string;
  masked_aadhaar: string | null;
  values: Record<string, unknown>;
  marks: ExtractedDocumentMark[];
  engine?: string | null;
  ocr_status?: string;
  confidence?: Record<string, unknown>;
  warnings?: unknown[];
  qr_result?: DocumentQrResultRecord | null;
  authenticity?: DocumentAuthenticity | null;
}

export interface DocumentVerdict {
  id: number;
  kind: string;
  label: string;
  filename: string;
  status: "pass" | "review" | "fail" | "pending";
  findings: number;
  critical: number;
  warnings: number;
  classification?: Record<string, unknown> | null;
  masked_aadhaar: string | null;
}

export interface MarkCorrectionResult {
  mark: ExtractMark;
  run: { id: number; status: string };
}

export interface ApplicationReview {
  id: number;
  status: string;
  priority: number;
  reasons: string[];
  run_id: number | null;
  assigned_to_email: string | null;
  decision_comment: string | null;
  decided_by_email: string | null;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ApplicationDetail extends Application {
  education: EducationRecord[];
  documents: DocumentRecord[];
  latest_run: Run | null;
  extracted_marks: ExtractMark[];
  review?: ApplicationReview | null;
  status_history: StatusHistoryEntry[];
}

export interface StudentAccessEvent {
  action: string;
  created_at: string;
  role_label: string;
}

export interface AdminAccessEvent {
  id: number;
  action: string;
  created_at: string;
  user_id: number | null;
  user_name: string | null;
  user_email: string | null;
  user_role: string | null;
  document_id: number | null;
  application_id: number | null;
  filename: string | null;
  ip: string | null;
  user_agent: string | null;
}

export interface StudentAccessHistory {
  items: StudentAccessEvent[];
  total: number;
}

export interface AdminAccessHistory {
  items: AdminAccessEvent[];
  total: number;
}

export interface AdminAccessPage extends AdminAccessHistory {
  page: number;
  page_size: number;
}

export interface AdminDocumentAccessParams {
  document_id?: number;
  application_id?: number;
  user?: string;
  action?: string;
  date_from?: string;
  date_to?: string;
  page?: number;
  page_size?: number;
}

export interface DocumentPreview {
  blob: Blob;
  hidden: boolean;
}

export interface ReviewQueueItem {
  id: number;
  application_id: number;
  reference: string;
  applicant_name: string;
  class_12_year: number | null;
  application_status: string;
  status: string;
  priority: number;
  reasons: string[];
  high_risk: boolean;
  run_id: number | null;
  overall: string | null;
  matched: number;
  mismatched: number;
  critical: number;
  warnings: number;
  ocr_confidence: number | null;
  assigned_to_email: string | null;
  decided_by_email: string | null;
  decision_comment: string | null;
  decided_at: string | null;
  created_at: string;
  updated_at: string;
  run_finished_at: string | null;
}

export interface ReviewQueue {
  items: ReviewQueueItem[];
  counts: Record<string, number>;
  total: number;
  page: number;
  page_size: number;
  generated_at: string;
}

export interface ApplicationList {
  items: Application[];
  total: number;
}

export interface AdminActivity {
  id: number;
  application_id: number;
  reference: string;
  applicant_name: string;
  class_12_year: number | null;
  status: string;
  overall: string | null;
  verdict: string | null;
  matched: number;
  mismatched: number;
  critical: number;
  warnings: number;
  engine: string | null;
  ocr_confidence: number | null;
  finished_at: string | null;
  error: string | null;
}

export interface AdminOverview {
  total_applications: number;
  students: number;
  by_status: Record<string, number>;
  open_reviews: number;
  mismatch_findings: number;
  photo_failures: number;
  recent: Application[];
  verified: number;
  processing: number;
  activity: AdminActivity[];
  generated_at: string;
}

export interface AccuracyTarget {
  value: number;
  target: number;
  met: boolean;
}

export interface AccuracyVariant {
  variant: string;
  cases: number;
  identity_accuracy: number;
  subject_recall: number;
  mark_accuracy: number;
  mean_confidence: number;
}

export interface AccuracyRule {
  rule: string;
  tested: number;
  correct: number;
  accuracy: number;
}

export interface AccuracyDocumentKind {
  kind: string;
  label: string;
  short: string;
  fixtures: number;
  fields_total: number;
  fields_correct: number;
  field_accuracy: number;
  classification_accuracy: number;
}

export interface AccuracyDocumentSummary {
  fixtures: number;
  fields_total: number;
  fields_correct: number;
  field_accuracy: number;
  classification_accuracy: number;
  checksum: { tested: number; correct: number; accuracy: number };
  by_kind: AccuracyDocumentKind[];
}

export interface AccuracyClassificationLabel {
  kind: string;
  label: string;
  short: string;
}

export interface AccuracyClassification {
  labels: AccuracyClassificationLabel[];
  matrix: number[][];
  correct: number;
  total: number;
  accuracy: number;
  by_expected: {
    kind: string;
    label: string;
    short: string;
    correct: number;
    total: number;
    accuracy: number;
  }[];
}

export interface AccuracyAuthenticityTamperRow {
  tamper_type: string;
  label: string;
  samples: number;
  detected: number;
  routed: number;
  high_band_detected: number;
  indicator_detected: number;
  qr_mismatch_detected: number;
  detection_rate: number;
}

export interface AccuracyAuthenticityCleanRow {
  clean_type: string;
  label: string;
  samples: number;
  false_positives: number;
  routed: number;
  indicator_flagged: number;
  false_positive_rate: number;
}

export interface AccuracyAuthenticityIndicatorRow {
  name: string;
  label: string;
  tampered_total: number;
  tampered_reliable: number;
  tampered_triggered: number;
  tampered_hit_rate: number;
  clean_total: number;
  clean_reliable: number;
  clean_triggered: number;
  clean_false_positive_rate: number;
  unreliable_count: number;
  unreliable_share: number;
  note: string;
  inactive: boolean;
  inactive_reason: string | null;
  status: string;
}

export interface AccuracyAuthenticityWeakSpot {
  kind: string;
  label: string;
  detail: string;
}

export interface AccuracyAuthenticityCase {
  id: string;
  label: string;
  kind: string | null;
  tamper_type: string | null;
  clean_type: string | null;
  recompressed: boolean;
  score: number | null;
  band: string | null;
  duplicate: boolean;
  routed: boolean;
  route_reasons: string[];
  triggered: string[];
  unreliable: string[];
  qr_status: string | null;
  detected: boolean;
  false_positive: boolean;
  indicator_flagged: boolean;
  error: string | null;
}

export interface AccuracyAuthenticitySummary {
  samples: number;
  tampered: {
    total: number;
    detected: number;
    routed: number;
    detection_rate: number;
    high_band_detected: number;
    indicator_detected: number;
    qr_mismatch_detected: number;
  };
  clean: {
    total: number;
    false_positives: number;
    routed: number;
    false_positive_rate: number;
    recompressed: {
      total: number;
      false_positives: number;
      routed: number;
      false_positive_rate: number;
    };
  };
  clean_routed_target: number;
  clean_routed_target_met: boolean;
  by_tamper: AccuracyAuthenticityTamperRow[];
  by_clean: AccuracyAuthenticityCleanRow[];
  indicators: AccuracyAuthenticityIndicatorRow[];
  unreliable_share: number;
  weak_spots: AccuracyAuthenticityWeakSpot[];
  cases: AccuracyAuthenticityCase[];
  definition: string;
}

export interface AccuracySummary {
  status: string;
  dataset: string;
  cases: number;
  field_accuracy: number;
  fields: { name: number; register_number: number; exam_year: number };
  mark_sheets?: {
    total: number;
    class_10: number;
    class_11: number;
    class_12: number;
  };
  subjects: {
    total: number;
    found: number;
    found_rate: number;
    marks_exact: number;
    mark_accuracy: number;
    rows_exact: number;
    max_marks_exact: number;
  };
  mismatch: {
    precision: number;
    recall: number;
    f1: number;
    tp: number;
    fp: number;
    fn: number;
    matrix: { tp: number; fp: number; fn: number; tn: number; accuracy: number };
  };
  comparison_engine: { precision: number; recall: number; f1: number; tp: number; fp: number; fn: number };
  missing: { precision: number; recall: number; f1: number; tp: number; fp: number; fn: number };
  extras: { expected: number; detected: number };
  ocr_confidence: number;
  mean_duration_ms: number;
  photos: {
    rule_accuracy: number;
    labels_correct: number;
    labels_total: number;
    critical_accuracy: number;
    critical_correct: number;
    fixtures: number;
    rules: AccuracyRule[];
    cases: {
      id: string;
      note: string;
      expected: Record<string, string>;
      actual: Record<string, string>;
      faces: number | null;
      expected_critical: string[];
      actual_critical: string[];
      critical_match: boolean;
      wrong: string[];
      error: string | null;
    }[];
  };
  documents?: AccuracyDocumentSummary;
  classification?: AccuracyClassification;
  authenticity?: AccuracyAuthenticitySummary | null;
  counts?: {
    class_12: number;
    class_11: number;
    mark_sheets: number;
    documents: number;
    photos: number;
  } | null;
  variants: AccuracyVariant[];
  targets: Record<
    "field_accuracy" | "document_field_accuracy" | "mismatch_recall" | "photo_rule_accuracy",
    AccuracyTarget
  >;
  errors: { case: string; variant: string; error: string }[];
  error?: string;
  finished_at?: string;
  started_at?: string | null;
}

export interface AccuracyRun {
  id: number;
  dataset: string;
  total_cases: number;
  status: string;
  summary: AccuracySummary;
  created_at: string;
  report_path: string;
}

export interface AccuracyHistoryEntry {
  id: number;
  dataset: string;
  total_cases: number;
  status: string;
  created_at: string;
  field_accuracy: number | null;
  document_accuracy: number | null;
  mismatch_recall: number | null;
  photo_accuracy: number | null;
}

export interface AccuracyResponse {
  latest: AccuracyRun | null;
  history: AccuracyHistoryEntry[];
  running: boolean;
}

export interface DocumentKindConfig {
  label: string;
  short: string;
  extractor: string;
  class_level?: number;
  slot: "single" | "multiple";
  required_fields: string[];
  generic_required?: boolean;
}

export interface MetaConfig {
  app: { name: string; programme: string; problem: string; timezone: string };
  subjects: {
    required: string[];
    by_class: Record<string, string[]>;
    known: string[];
    fuzzy_threshold: number;
  };
  uploads: { max_mb: number; extensions: string[]; max_pages: number };
  photo: {
    min_width: number;
    min_height: number;
    max_width: number;
    max_height: number;
    min_aspect_ratio: number;
    max_aspect_ratio: number;
    min_size_kb: number;
    max_size_kb: number;
    allowed_formats: string[];
    min_sharpness: number;
    min_brightness: number;
    max_brightness: number;
    face_check: boolean;
  };
  ocr: { engine: string; low_confidence: number };
  documents: {
    kinds: Record<string, DocumentKindConfig>;
    field_labels: Record<string, string>;
    classifier: { min_score: number; ambiguous_margin: number };
    aadhaar: {
      number_length: number;
      mask_prefix: string;
      qr: { required: boolean; mismatch_severity: string };
    };
    income: {
      max_annual_income: number;
      validity_months: number;
      future_tolerance_days: number;
    };
    community: { known_values: string[]; future_tolerance_days: number };
    first_graduate: { future_tolerance_days: number };
  };
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (init.body && !(init.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...init, headers });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check that the API is running.");
  }

  if (response.status === 401) {
    setToken(null);
    window.dispatchEvent(new Event("maatram:unauthorized"));
  }

  if (response.status === 204) return undefined as T;

  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = text;
    }
  }

  if (!response.ok) {
    const detail =
      typeof body === "object" && body && "detail" in body
        ? formatDetail((body as { detail: unknown }).detail)
        : `Request failed (${response.status})`;
    throw new ApiError(response.status, detail);
  }

  return body as T;
}

function formatDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        if (item && typeof item === "object" && "msg" in item) {
          const field = "loc" in item ? String((item.loc as unknown[]).slice(-1)[0]) : "field";
          return `${field}: ${String((item as { msg: unknown }).msg)}`;
        }
        return String(item);
      })
      .join(". ");
  }
  return "Something went wrong. Try again.";
}

/**
 * Uploads with XMLHttpRequest rather than fetch: file uploads are the one
 * place where real progress matters, and fetch still cannot report it.
 */
export function uploadDocument(
  applicationId: number | string,
  file: File,
  kind: Exclude<DocumentKind, "other"> | "auto",
  onProgress?: (percent: number) => void,
): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", `${API_BASE}/applications/${applicationId}/documents`);
    const token = getToken();
    if (token) request.setRequestHeader("Authorization", `Bearer ${token}`);

    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable && onProgress) {
        onProgress(Math.round((event.loaded / event.total) * 100));
      }
    });

    request.addEventListener("load", () => {
      let body: unknown = null;
      try {
        body = JSON.parse(request.responseText);
      } catch {
        body = null;
      }
      if (request.status >= 200 && request.status < 300) {
        resolve(body as UploadResult);
        return;
      }
      if (request.status === 401) {
        setToken(null);
        window.dispatchEvent(new Event("maatram:unauthorized"));
      }
      const detail =
        body && typeof body === "object" && "detail" in body
          ? formatDetail((body as { detail: unknown }).detail)
          : `Upload failed (${request.status})`;
      reject(new ApiError(request.status, detail));
    });

    request.addEventListener("error", () => {
      reject(new ApiError(0, "Cannot reach the server. Check that the API is running."));
    });

    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file);
    request.send(form);
  });
}

function authHeaders(): Headers {
  const headers = new Headers();
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  return headers;
}

async function fetchBlob(
  path: string,
  fallback: string,
): Promise<{ blob: Blob; response: Response }> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { headers: authHeaders() });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check that the API is running.");
  }
  if (response.status === 401) {
    setToken(null);
    window.dispatchEvent(new Event("maatram:unauthorized"));
  }
  if (!response.ok) {
    let detail = fallback;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (body?.detail) detail = formatDetail(body.detail);
    } catch {
      /* the server did not send JSON */
    }
    throw new ApiError(response.status, detail);
  }
  return { blob: await response.blob(), response };
}

export async function documentPreview(documentId: number): Promise<DocumentPreview> {
  const { blob, response } = await fetchBlob(
    `/documents/${documentId}/preview`,
    "The preview could not be prepared.",
  );
  const contentType = (response.headers.get("content-type") ?? blob.type ?? "")
    .split(";")[0]
    .trim()
    .toLowerCase();
  return {
    blob,
    hidden:
      response.headers.get("x-preview-hidden") === "true" ||
      contentType === "image/svg+xml",
  };
}

export async function documentBlob(documentId: number): Promise<Blob> {
  const { blob } = await fetchBlob(
    `/documents/${documentId}/file`,
    "Could not open the stored file.",
  );
  return blob;
}

export async function documentDownloadBlob(documentId: number): Promise<Blob> {
  const { blob } = await fetchBlob(
    `/documents/${documentId}/file?download=1`,
    "Could not download the stored file.",
  );
  return blob;
}

export function documentExtracted(documentId: number): Promise<ExtractedDocument> {
  return request<ExtractedDocument>(`/documents/${documentId}/extracted`);
}

export async function reportBlob(applicationId: number | string): Promise<Blob> {
  const headers = new Headers();
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(`${API_BASE}/applications/${applicationId}/report.pdf`, { headers });
  if (!response.ok) {
    if (response.status === 401) {
      setToken(null);
      window.dispatchEvent(new Event("maatram:unauthorized"));
    }
    let detail = "The report could not be built.";
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (body?.detail) detail = formatDetail(body.detail);
    } catch {
      /* the server did not send JSON */
    }
    throw new ApiError(response.status, detail);
  }
  return response.blob();
}

export const api = {
  login: (email: string, password: string) =>
    request<{ access_token: string; token_type: string; user: User }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  register: (full_name: string, email: string, password: string) =>
    request<{ access_token: string; token_type: string; user: User }>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ full_name, email, password }),
    }),
  me: () => request<User>("/auth/me"),
  config: () => request<MetaConfig>("/meta/config"),
  applications: (params?: { q?: string; status?: string; page?: number; page_size?: number }) => {
    const query = new URLSearchParams();
    if (params?.q) query.set("q", params.q);
    if (params?.status) query.set("status", params.status);
    if (params?.page) query.set("page", String(params.page));
    if (params?.page_size) query.set("page_size", String(params.page_size));
    const suffix = query.toString() ? `?${query}` : "";
    return request<ApplicationList>(`/applications${suffix}`);
  },
  application: (id: number | string) => request<ApplicationDetail>(`/applications/${id}`),
  applicationDocumentAccess: (id: number | string) =>
    request<StudentAccessHistory | AdminAccessHistory>(`/applications/${id}/document-access`),
  validateApplication: (id: number | string) =>
    request<Run>(`/applications/${id}/validate`, { method: "POST" }),
  deleteDocument: (documentId: number) =>
    request<void>(`/documents/${documentId}`, { method: "DELETE" }),
  correctExtractedMark: (
    documentId: number,
    markId: number,
    payload: { subject: string | null; marks_obtained: number },
  ) =>
    request<MarkCorrectionResult>(`/admin/documents/${documentId}/marks/${markId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  createApplication: (payload: {
    applicant_name: string;
    date_of_birth: string;
    father_name: string;
    mother_name: string;
    phone: string;
    address: string;
    is_orphan: boolean;
    is_first_graduate: boolean;
    class_10: EducationRecordInput;
    class_11: EducationRecordInput | null;
    class_12: EducationRecordInput;
  }) =>
    request<ApplicationDetail>("/applications", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  adminOverview: () => request<AdminOverview>("/admin/overview"),
  adminDocumentAccess: (params: AdminDocumentAccessParams = {}) => {
    const query = new URLSearchParams();
    if (params.document_id !== undefined) {
      query.set("document_id", String(params.document_id));
    }
    if (params.application_id !== undefined) {
      query.set("application_id", String(params.application_id));
    }
    if (params.user) query.set("user", params.user);
    if (params.action) query.set("action", params.action);
    if (params.date_from) query.set("date_from", params.date_from);
    if (params.date_to) query.set("date_to", params.date_to);
    if (params.page) query.set("page", String(params.page));
    if (params.page_size) query.set("page_size", String(params.page_size));
    const suffix = query.toString() ? `?${query}` : "";
    return request<AdminAccessPage>(`/admin/document-access${suffix}`);
  },
  reviews: (status = "active", page = 1) =>
    request<ReviewQueue>(`/admin/reviews?status=${status}&page=${page}`),
  decideReview: (reviewId: number, decision: "approve" | "reject", comment: string) =>
    request<{
      id: number;
      status: string;
      application_id: number;
      application_status: string;
      decided_at: string;
      decided_by_email: string;
    }>(`/admin/reviews/${reviewId}/${decision}`, {
      method: "POST",
      body: JSON.stringify({ comment }),
    }),
  accuracy: () => request<AccuracyResponse>("/admin/accuracy"),
  runAccuracy: () =>
    request<{ id: number; status: string }>("/admin/accuracy/run", { method: "POST" }),
  audit: (page = 1, applicationId?: number) =>
    request<{ total: number; items: AuditEntry[] }>(
      `/admin/audit?page=${page}${applicationId ? `&application_id=${applicationId}` : ""}`,
    ),
  notifications: (params?: {
    unread_only?: boolean;
    page?: number;
    page_size?: number;
  }) => {
    const query = new URLSearchParams();
    if (params?.unread_only) query.set("unread_only", "true");
    if (params?.page) query.set("page", String(params.page));
    if (params?.page_size) query.set("page_size", String(params.page_size));
    const suffix = query.toString() ? `?${query}` : "";
    return request<NotificationList>(`/notifications${suffix}`);
  },
  notificationUnreadCount: () =>
    request<{ unread: number }>("/notifications/unread-count"),
  markNotificationRead: (id: number) =>
    request<NotificationItem>(`/notifications/${id}/read`, { method: "POST" }),
  markAllNotificationsRead: () =>
    request<{ updated: number; unread: number }>("/notifications/read-all", {
      method: "POST",
    }),
  notificationPreferences: () =>
    request<NotificationPreferences>("/notifications/preferences"),
  updateNotificationPreferences: (payload: NotificationPreferencesInput) =>
    request<NotificationPreferences>("/notifications/preferences", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
};

export interface NotificationItem {
  id: number;
  event_type: string;
  title_en: string;
  title_ta: string;
  message_en: string;
  message_ta: string;
  application_id: number | null;
  is_read: boolean;
  created_at: string;
}

export interface NotificationList {
  items: NotificationItem[];
  total: number;
  unread: number;
}

export interface NotificationPreferences {
  email_enabled: boolean;
  sms_enabled: boolean;
  whatsapp_enabled: boolean;
  email: string | null;
  phone: string | null;
  whatsapp: string | null;
  contacts_confirmed: boolean;
  contacts_confirmed_at: string | null;
}

export interface NotificationPreferencesInput {
  email_enabled: boolean;
  sms_enabled: boolean;
  whatsapp_enabled: boolean;
  email: string | null;
  phone: string | null;
  whatsapp: string | null;
  confirm_contacts: boolean;
}

export interface AuditEntry {
  id: number;
  action: string;
  entity_type: string;
  entity_id: number | null;
  application_id: number | null;
  actor_email: string | null;
  detail: Record<string, unknown>;
  ip: string | null;
  created_at: string;
}
