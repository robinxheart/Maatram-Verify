"""English and Tamil notification message catalogue.

TAMIL REVIEW REQUIRED: every Tamil string in this module is a first-pass
translation and must be reviewed by a native Tamil speaker before production
launch. Short SMS/WhatsApp texts deliberately contain no marks, document
details or Aadhaar numbers; only fixed event wording and the application
reference are used.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.models.enums import NotificationEvent

TAMIL_REVIEW_STATUS = "needs-native-speaker-review"


@dataclass(frozen=True)
class EventTemplate:
    title_en: str
    title_ta: str
    body_en: str
    body_ta: str
    short_en: str
    short_ta: str


@dataclass(frozen=True)
class RenderedMessage:
    title_en: str
    title_ta: str
    message_en: str
    message_ta: str
    short_en: str
    short_ta: str


# TAMIL REVIEW REQUIRED: all Tamil values below need native-speaker review.
CATALOGUE: dict[NotificationEvent, EventTemplate] = {
    NotificationEvent.submitted: EventTemplate(
        title_en="Application submitted",
        title_ta="விண்ணப்பம் சமர்ப்பிக்கப்பட்டது",
        body_en=(
            "Your application {reference} was submitted successfully. "
            "We will notify you as the checks progress."
        ),
        body_ta=(
            "உங்கள் விண்ணப்பம் {reference} வெற்றிகரமாக சமர்ப்பிக்கப்பட்டது. "
            "சரிபார்ப்பு முன்னேறும்போது உங்களுக்குத் தெரிவிப்போம்."
        ),
        short_en=(
            "Maatram Verify: Your application was submitted. "
            "Track status in your portal."
        ),
        short_ta=(
            "Maatram Verify: உங்கள் விண்ணப்பம் சமர்ப்பிக்கப்பட்டது. "
            "நிலையை உங்கள் போர்ட்டலில் பாருங்கள்."
        ),
    ),
    NotificationEvent.verification_progress: EventTemplate(
        title_en="Verification update",
        title_ta="சரிபார்ப்பு புதுப்பிப்பு",
        body_en=(
            "Your application {reference} is progressing through verification. "
            "Check your portal for the latest status."
        ),
        body_ta=(
            "உங்கள் விண்ணப்பம் {reference} சரிபார்ப்பில் முன்னேறுகிறது. "
            "சமீபத்திய நிலையை உங்கள் போர்ட்டலில் பாருங்கள்."
        ),
        short_en="Maatram Verify: Your application verification is in progress.",
        short_ta="Maatram Verify: உங்கள் விண்ணப்ப சரிபார்ப்பு நடைபெறுகிறது.",
    ),
    NotificationEvent.approved: EventTemplate(
        title_en="Application approved",
        title_ta="விண்ணப்பம் அங்கீகரிக்கப்பட்டது",
        body_en="Your application {reference} was approved.",
        body_ta="உங்கள் விண்ணப்பம் {reference} அங்கீகரிக்கப்பட்டது.",
        short_en="Maatram Verify: Your application was approved.",
        short_ta="Maatram Verify: உங்கள் விண்ணப்பம் அங்கீகரிக்கப்பட்டது.",
    ),
    NotificationEvent.rejected: EventTemplate(
        title_en="Application rejected",
        title_ta="விண்ணப்பம் நிராகரிக்கப்பட்டது",
        body_en=(
            "Your application {reference} was rejected. "
            "Reason: {reason}. You may appeal by {deadline}."
        ),
        body_ta=(
            "உங்கள் விண்ணப்பம் {reference} நிராகரிக்கப்பட்டது. "
            "காரணம்: {reason}. {deadline} வரை மேல்முறையீடு செய்யலாம்."
        ),
        short_en=(
            "Maatram Verify: Your application was rejected. "
            "Open your portal for the reason and appeal deadline."
        ),
        short_ta=(
            "Maatram Verify: உங்கள் விண்ணப்பம் நிராகரிக்கப்பட்டது. "
            "காரணம் மற்றும் மேல்முறையீட்டு காலக்கெடு உங்கள் போர்ட்டலில் உள்ளது."
        ),
    ),
    NotificationEvent.document_mismatch: EventTemplate(
        title_en="Document needs attention",
        title_ta="ஆவணத்தில் கவனம் தேவை",
        body_en=(
            "A document in application {reference} needs attention. "
            "Check your portal for the next step."
        ),
        body_ta=(
            "விண்ணப்பம் {reference} இல் உள்ள ஒரு ஆவணத்திற்கு கவனம் தேவை. "
            "அடுத்த படிநிலைக்கு உங்கள் போர்ட்டலைப் பாருங்கள்."
        ),
        short_en="Maatram Verify: A document needs attention. Check your portal.",
        short_ta=(
            "Maatram Verify: ஒரு ஆவணத்திற்கு கவனம் தேவை. "
            "உங்கள் போர்ட்டலைப் பாருங்கள்."
        ),
    ),
    NotificationEvent.correction_requested: EventTemplate(
        title_en="Correction requested",
        title_ta="திருத்தம் கோரப்பட்டுள்ளது",
        body_en=(
            "A correction is requested for application {reference}. "
            "Check your portal for details."
        ),
        body_ta=(
            "விண்ணப்பம் {reference} க்கு திருத்தம் கோரப்பட்டுள்ளது. "
            "விவரங்களுக்கு உங்கள் போர்ட்டலைப் பாருங்கள்."
        ),
        short_en="Maatram Verify: A correction is requested. Check your portal.",
        short_ta=(
            "Maatram Verify: திருத்தம் கோரப்பட்டுள்ளது. "
            "உங்கள் போர்ட்டலைப் பாருங்கள்."
        ),
    ),
    NotificationEvent.appeal_received: EventTemplate(
        title_en="Appeal received",
        title_ta="மேல்முறையீடு பெறப்பட்டது",
        body_en="Your appeal for application {reference} was received.",
        body_ta="விண்ணப்பம் {reference} க்கான உங்கள் மேல்முறையீடு பெறப்பட்டது.",
        short_en="Maatram Verify: Your appeal was received.",
        short_ta="Maatram Verify: உங்கள் மேல்முறையீடு பெறப்பட்டது.",
    ),
    NotificationEvent.appeal_decision: EventTemplate(
        title_en="Appeal decision",
        title_ta="மேல்முறையீட்டு முடிவு",
        body_en=(
            "A decision is available for the appeal on application {reference}. "
            "Check your portal."
        ),
        body_ta=(
            "விண்ணப்பம் {reference} இன் மேல்முறையீட்டிற்கான முடிவு கிடைக்கிறது. "
            "உங்கள் போர்ட்டலைப் பாருங்கள்."
        ),
        short_en="Maatram Verify: Your appeal decision is available in your portal.",
        short_ta=(
            "Maatram Verify: உங்கள் மேல்முறையீட்டு முடிவு "
            "உங்கள் போர்ட்டலில் உள்ளது."
        ),
    ),
    NotificationEvent.new_application: EventTemplate(
        title_en="New application",
        title_ta="புதிய விண்ணப்பம்",
        body_en="Application {reference} was submitted and is ready for checks.",
        body_ta=(
            "விண்ணப்பம் {reference} சமர்ப்பிக்கப்பட்டது; "
            "சரிபார்ப்பிற்குத் தயாராக உள்ளது."
        ),
        short_en="Maatram Verify admin: New application {reference} was submitted.",
        short_ta=(
            "Maatram Verify admin: புதிய விண்ணப்பம் {reference} "
            "சமர்ப்பிக்கப்பட்டது."
        ),
    ),
    NotificationEvent.suspicious_document: EventTemplate(
        title_en="Suspicious document",
        title_ta="சந்தேகத்திற்குரிய ஆவணம்",
        body_en=(
            "Application {reference} has a document flagged for manual review."
        ),
        body_ta=(
            "விண்ணப்பம் {reference} இல் ஒரு ஆவணம் கைமுறை மதிப்பாய்வுக்கு "
            "குறிக்கப்பட்டுள்ளது."
        ),
        short_en=(
            "Maatram Verify admin: A document in application {reference} "
            "needs review."
        ),
        short_ta=(
            "Maatram Verify admin: விண்ணப்பம் {reference} இல் உள்ள ஒரு ஆவணம் "
            "மதிப்பாய்வு தேவை."
        ),
    ),
    NotificationEvent.verification_failure: EventTemplate(
        title_en="Verification failed",
        title_ta="சரிபார்ப்பு தோல்வியடைந்தது",
        body_en=(
            "Verification for application {reference} did not finish and needs "
            "admin review."
        ),
        body_ta=(
            "விண்ணப்பம் {reference} இன் சரிபார்ப்பு முடியவில்லை; "
            "நிர்வாக மதிப்பாய்வு தேவை."
        ),
        short_en=(
            "Maatram Verify admin: Verification failed for application {reference}."
        ),
        short_ta=(
            "Maatram Verify admin: விண்ணப்பம் {reference} இன் "
            "சரிபார்ப்பு தோல்வியடைந்தது."
        ),
    ),
    NotificationEvent.pending_review: EventTemplate(
        title_en="Review pending",
        title_ta="மதிப்பாய்வு நிலுவையில் உள்ளது",
        body_en="Application {reference} is waiting for admin review.",
        body_ta="விண்ணப்பம் {reference} நிர்வாக மதிப்பாய்விற்காக காத்திருக்கிறது.",
        short_en="Maatram Verify admin: Application {reference} needs review.",
        short_ta=(
            "Maatram Verify admin: விண்ணப்பம் {reference} "
            "மதிப்பாய்வு தேவை."
        ),
    ),
    NotificationEvent.new_appeal: EventTemplate(
        title_en="New appeal",
        title_ta="புதிய மேல்முறையீடு",
        body_en="A new appeal was filed for application {reference}.",
        body_ta=(
            "விண்ணப்பம் {reference} க்கு புதிய மேல்முறையீடு தாக்கல் செய்யப்பட்டது."
        ),
        short_en=(
            "Maatram Verify admin: A new appeal was filed for application "
            "{reference}."
        ),
        short_ta=(
            "Maatram Verify admin: விண்ணப்பம் {reference} க்கு புதிய "
            "மேல்முறையீடு தாக்கல் செய்யப்பட்டது."
        ),
    ),
}


def render_event(
    event: NotificationEvent | str,
    *,
    reference: str = "",
    public_reason: str = "",
    appeal_deadline: str = "",
) -> RenderedMessage:
    """Render one catalogue entry with already-sanitised context values."""

    key = NotificationEvent(event)
    template = CATALOGUE[key]
    values = {
        "reference": reference,
        "reason": public_reason,
        "deadline": appeal_deadline,
    }
    return RenderedMessage(
        title_en=template.title_en.format(**values),
        title_ta=template.title_ta.format(**values),
        message_en=template.body_en.format(**values),
        message_ta=template.body_ta.format(**values),
        short_en=template.short_en.format(**values),
        short_ta=template.short_ta.format(**values),
    )
