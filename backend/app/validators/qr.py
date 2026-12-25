"""Deterministic QR payload parsing and field comparison.

Payloads are parsed defensively from common Aadhaar QR encodings (XML, JSON,
query strings and best-effort secure binary payloads). Only the last four
digits of an Aadhaar number are ever returned or stored; the full number from
a QR payload is discarded immediately after the last four digits are taken.
No payload content is logged.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
import urllib.parse
import xml.etree.ElementTree as ElementTree
import zlib
from datetime import date, datetime
from typing import Any, Mapping, Sequence

from app.validators.aadhaar import (
    QR_SIGNATURE_STATUS_TEXTS,
    candidates,
    digits_only,
    redact_text,
    status_text_for,
)

_UID_KEYS = {
    "uid",
    "aadhaar",
    "aadhaar_number",
    "aadhaar_no",
    "aadhar",
    "aadhar_number",
    "aadhaar_uid",
}
_LAST4_KEYS = {"last4", "last_4", "uid_last4", "aadhaar_last4", "last_four"}
_NAME_KEYS = {"name", "full_name", "fullname", "applicant_name"}
_DOB_KEYS = {"dob", "date_of_birth", "dateofbirth", "birth_date", "birthdate"}
_YOB_KEYS = {"yob", "year_of_birth", "yearofbirth", "birth_year", "birthyear"}
_GENDER_KEYS = {"gender", "sex"}
_ADDRESS_KEYS = {"address", "full_address", "residential_address"}
_ADDRESS_PARTS = (
    "house",
    "street",
    "loc",
    "vtc",
    "po",
    "subdist",
    "dist",
    "state",
    "pc",
    "landmark",
    "building",
    "careof",
    "co",
    "country",
)
_SIGNATURE_KEYS = {"signature", "sig", "digital_signature"}
_SIGNED_DATA_KEYS = {"signed_data", "signeddata", "message"}

_MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)

_ZLIB_MAX_OUTPUT = 64_000
_SECURE_PAYLOAD_LIMIT = 12_000


def _clean(value: Any) -> str:
    return " ".join(str(value or "").replace("\u00a0", " ").split()).strip()


def _normalise_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key or "").strip().casefold()).strip("_")


def _normalise_compare(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", _clean(value).casefold()).strip()


def _parse_date(value: Any) -> date | None:
    text = _clean(value)
    if not text:
        return None
    match = re.search(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", text)
    if match:
        day, month, year = (int(part) for part in match.groups())
        try:
            return date(year, month, day)
        except ValueError:
            pass
    iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        except ValueError:
            pass
    for fmt in ("%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    match = re.search(
        rf"\b(\d{{1,2}})\s+({'|'.join(_MONTHS)}|{'|'.join(m[:3] for m in _MONTHS)})\.?,?\s+(\d{{4}})\b",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(
                    f"{match.group(1)} {match.group(2)} {match.group(3)}", fmt
                ).date()
            except ValueError:
                continue
    return None


def _canonical_gender(value: Any) -> str:
    token = re.sub(r"[^a-z]", "", _clean(value).casefold())
    if token in {"m", "male", "1"}:
        return "male"
    if token in {"f", "female", "2"}:
        return "female"
    if token in {"t", "transgender", "3", "tg"}:
        return "transgender"
    if token in {"o", "other", "4"}:
        return "other"
    return token


def _extract_signature(value: Any) -> bytes | str | None:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    text = str(value).strip()
    if not text:
        return None
    if text.startswith("0x"):
        try:
            return bytes.fromhex(text[2:])
        except ValueError:
            return text
    compact = text.replace(" ", "").replace("\n", "")
    if compact and len(compact) % 2 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", compact):
        try:
            return bytes.fromhex(compact)
        except ValueError:
            pass
    try:
        return base64.b64decode(compact + "=" * (-len(compact) % 4), validate=True)
    except (binascii.Error, ValueError):
        return text


def _decimal_to_bytes(decimal: str) -> bytes:
    """Convert a base-10 integer string to big-endian bytes in chunks."""

    value = 0
    for index in range(0, len(decimal), 9):
        chunk = decimal[index : index + 9]
        value = value * (10 ** len(chunk)) + int(chunk)
    if value <= 0:
        return b""
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


def _decompress_candidates(
    payload: str,
) -> list[tuple[bytes, bytes, bytes]]:
    """Best-effort extraction of decompressed data, signed bytes and signature."""

    cleaned = re.sub(r"\s+", "", payload)
    if not cleaned.isdigit() or len(cleaned) < 16:
        return []
    if len(cleaned) > _SECURE_PAYLOAD_LIMIT:
        return []
    raw_candidates: list[bytes] = []
    # Some encoders pack each byte as a zero-padded three-digit group.
    for offset in (0, 1):
        body = cleaned[offset:]
        if len(body) >= 3 and len(body) % 3 == 0:
            values = [int(body[i : i + 3]) for i in range(0, len(body), 3)]
            if values and all(item <= 255 for item in values):
                raw_candidates.append(bytes(values))
                if offset == 1:
                    raw_candidates.append(bytes(values[1:]))
    try:
        raw_candidates.append(_decimal_to_bytes(cleaned))
        raw_candidates.append(_decimal_to_bytes(cleaned[1:]))
    except (ValueError, OverflowError):
        pass

    extracted: list[tuple[bytes, bytes, bytes]] = []
    seen: set[bytes] = set()
    for raw in raw_candidates:
        for start in range(0, min(5, len(raw))):
            candidate = raw[start:]
            if not candidate or candidate in seen:
                continue
            seen.add(candidate)
            for wbits in (zlib.MAX_WBITS, 16 + zlib.MAX_WBITS):
                try:
                    decompressor = zlib.decompressobj(wbits)
                    output = decompressor.decompress(candidate, _ZLIB_MAX_OUTPUT)
                except zlib.error:
                    continue
                if output:
                    trailing = decompressor.unused_data
                    compressed = (
                        candidate[: len(candidate) - len(trailing)]
                        if trailing
                        else candidate
                    )
                    extracted.append((output, compressed, trailing))
                    break
            if candidate[:1] == b"<" or candidate.lstrip().startswith((b"{", b"[")):
                extracted.append((candidate, candidate, b""))
    return extracted


def _pairs_from_structured(text: str) -> tuple[dict[str, str], Any, Any] | None:
    stripped = text.strip()
    if not stripped:
        return None
    pairs: dict[str, str] = {}
    signed_data: Any = None
    signature: Any = None

    if stripped.startswith("<"):
        try:
            root = ElementTree.fromstring(stripped)
        except ElementTree.ParseError:
            root = None
        if root is not None:
            for element in [root, *list(root.iter())]:
                for key, value in element.attrib.items():
                    pairs[_normalise_key(key)] = str(value)
                if element is not root and element.text and element.text.strip():
                    pairs.setdefault(_normalise_key(element.tag), element.text.strip())
            return pairs, signed_data, signature

    if stripped.startswith("{") or stripped.startswith("["):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            nested = data.get("data")
            for key, value in data.items():
                normalised = _normalise_key(key)
                if normalised in _SIGNATURE_KEYS and not isinstance(value, (dict, list)):
                    signature = value
                elif normalised in _SIGNED_DATA_KEYS and not isinstance(value, (dict, list)):
                    if normalised != "data" or "signature" in {
                        _normalise_key(item) for item in data
                    } or "sig" in {_normalise_key(item) for item in data}:
                        signed_data = value
                elif isinstance(value, dict):
                    continue
                elif value is not None and not isinstance(value, list):
                    pairs.setdefault(normalised, str(value))
            if isinstance(nested, dict):
                for key, value in nested.items():
                    if value is not None and not isinstance(value, (dict, list)):
                        pairs.setdefault(_normalise_key(key), str(value))
            return pairs, signed_data, signature
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    for key, value in item.items():
                        if value is not None and not isinstance(value, (dict, list)):
                            pairs.setdefault(_normalise_key(key), str(value))
            return pairs, signed_data, signature

    if "=" in stripped or ":" in stripped:
        for match in re.finditer(
            r"([A-Za-z_][A-Za-z0-9_ .\-]*?)\s*[:=]\s*([^&;\n|]+)", stripped
        ):
            key = _normalise_key(match.group(1))
            value = _clean(match.group(2))
            if not key or not value:
                continue
            if key in _SIGNATURE_KEYS:
                signature = value
            elif key in _SIGNED_DATA_KEYS:
                signed_data = value
            else:
                pairs.setdefault(key, value)
    return pairs, signed_data, signature


def _fields_from_pairs(pairs: Mapping[str, str]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    address_parts: list[str] = []
    for key, value in pairs.items():
        normalised = _normalise_key(key)
        text = _clean(value)
        if not text:
            continue
        if normalised in _UID_KEYS:
            number = digits_only(text)
            if len(number) >= 4:
                fields.setdefault("aadhaar_last4", number[-4:])
        elif normalised in _LAST4_KEYS:
            number = digits_only(text)
            if len(number) >= 4:
                fields.setdefault("aadhaar_last4", number[-4:])
        elif normalised in _NAME_KEYS:
            fields.setdefault("name", text)
        elif normalised in _DOB_KEYS:
            parsed = _parse_date(text)
            fields.setdefault("date_of_birth", parsed.isoformat() if parsed else text)
            if parsed is not None:
                fields.setdefault("year_of_birth", parsed.year)
        elif normalised in _YOB_KEYS:
            year = re.search(r"\b(1[89]\d{2}|20\d{2})\b", text)
            if year:
                fields.setdefault("year_of_birth", int(year.group(1)))
        elif normalised in _GENDER_KEYS:
            fields.setdefault("gender", _canonical_gender(text))
        elif normalised in _ADDRESS_KEYS:
            fields.setdefault("address", text)
        elif normalised in _ADDRESS_PARTS:
            if text not in address_parts:
                address_parts.append(text)
    if address_parts and not fields.get("address"):
        fields["address"] = ", ".join(address_parts)
    return fields


def _parse_payload(payload: str) -> tuple[dict[str, Any], Any, Any]:
    raw = str(payload or "").strip()
    if not raw:
        return {}, None, None
    decoded = urllib.parse.unquote(raw) if "%" in raw else raw
    decoded = decoded.strip()

    # Numeric payloads may be a secure QR encoding of compressed signed data.
    if re.sub(r"\s+", "", decoded).isdigit() and len(re.sub(r"\s+", "", decoded)) >= 16:
        for binary, compressed, trailing in _decompress_candidates(decoded):
            try:
                text = binary.decode("utf-8")
            except UnicodeDecodeError:
                continue
            parsed = _pairs_from_structured(text)
            if parsed is None:
                continue
            pairs, signed, signature = parsed
            fields = _fields_from_pairs(pairs)
            if fields:
                return fields, compressed if signed is None else signed, signature or trailing

    parsed = _pairs_from_structured(decoded)
    if parsed is not None:
        pairs, signed, signature = parsed
        fields = _fields_from_pairs(pairs)
        if signed is None and signature is not None:
            signed = decoded.encode("utf-8")
        if fields:
            return fields, signed, signature

    # Fallback: a plain payload that merely contains a printed number group.
    for number in candidates(decoded):
        if len(number) == 12:
            return {"aadhaar_last4": number[-4:]}, None, None
    return {}, None, None


def parse_qr_payloads(payloads: Sequence[str]) -> dict[str, Any]:
    """Parse the first usable fields from QR payloads without retaining uid."""

    fields: dict[str, Any] = {}
    signed_data: Any = None
    signature: Any = None
    parsed_any = False
    for payload in payloads or []:
        if not isinstance(payload, str) or not payload.strip():
            continue
        item_fields, item_signed, item_signature = _parse_payload(payload)
        if item_fields or item_signed is not None or item_signature is not None:
            parsed_any = True
        for key, value in item_fields.items():
            fields.setdefault(key, value)
        if signed_data is None and item_signed is not None:
            signed_data = item_signed
        if signature is None and item_signature is not None:
            signature = item_signature
        if fields.get("aadhaar_last4") and signature is None:
            # A later payload may carry the signature for the same document.
            continue
    return {
        "fields": fields,
        "signed_data": signed_data,
        "signature": signature,
        "parsed": parsed_any,
    }


def compare_qr_fields(
    qr_fields: Mapping[str, Any], document_fields: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    """Compare parsed QR fields with printed OCR values one by one."""

    comparisons: dict[str, dict[str, Any]] = {}

    def record(field: str, qr_value: Any, document_value: Any, matched: bool) -> None:
        comparisons[field] = {
            "qr": qr_value,
            "document": document_value,
            "match": bool(matched),
        }

    qr_last4 = qr_fields.get("aadhaar_last4")
    if qr_last4:
        document_last4 = digits_only(str(document_fields.get("aadhaar_last4") or ""))
        document_last4 = document_last4[-4:] if len(document_last4) >= 4 else None
        record(
            "aadhaar_last4",
            str(qr_last4)[-4:],
            document_last4,
            bool(document_last4 and str(qr_last4)[-4:] == document_last4),
        )

    qr_name = qr_fields.get("name")
    if qr_name:
        document_name = _clean(document_fields.get("name")) or None
        qr_clean = _clean(qr_name)
        record(
            "name",
            qr_clean,
            document_name,
            bool(
                document_name
                and _normalise_compare(qr_clean) == _normalise_compare(document_name)
            ),
        )

    qr_dob = qr_fields.get("date_of_birth")
    qr_year = qr_fields.get("year_of_birth")
    document_dob = document_fields.get("date_of_birth")
    document_year = document_fields.get("year_of_birth")
    if qr_dob:
        qr_date = _parse_date(qr_dob)
        doc_date = _parse_date(document_dob)
        if doc_date is not None:
            matched = qr_date is not None and qr_date == doc_date
            record(
                "date_of_birth",
                qr_date.isoformat() if qr_date else _clean(qr_dob),
                doc_date.isoformat(),
                matched,
            )
        elif document_year is not None:
            year = qr_date.year if qr_date else qr_year
            record(
                "date_of_birth",
                qr_date.isoformat() if qr_date else _clean(qr_dob),
                str(document_year),
                bool(year is not None and int(year) == int(document_year)),
            )
        else:
            record(
                "date_of_birth",
                qr_date.isoformat() if qr_date else _clean(qr_dob),
                None,
                False,
            )
    elif qr_year:
        doc_year = document_year
        if doc_year is None and document_dob:
            doc_date = _parse_date(document_dob)
            doc_year = doc_date.year if doc_date else None
        record(
            "year_of_birth",
            int(qr_year),
            int(doc_year) if doc_year is not None else None,
            bool(doc_year is not None and int(qr_year) == int(doc_year)),
        )

    qr_gender = qr_fields.get("gender")
    if qr_gender:
        document_gender = _clean(document_fields.get("gender")) or None
        record(
            "gender",
            _canonical_gender(qr_gender),
            _canonical_gender(document_gender) if document_gender else None,
            bool(
                document_gender
                and _canonical_gender(qr_gender) == _canonical_gender(document_gender)
            ),
        )

    qr_address = qr_fields.get("address")
    if qr_address:
        document_address = _clean(document_fields.get("address")) or None
        record(
            "address",
            _clean(qr_address),
            document_address,
            bool(
                document_address
                and _normalise_compare(qr_address)
                == _normalise_compare(document_address)
            ),
        )

    return comparisons


def assess_qr(
    payloads: Sequence[str],
    document_fields: Mapping[str, Any],
    *,
    detected: bool = False,
) -> dict[str, Any]:
    """Compare QR content with OCR fields and return a deterministic summary."""

    usable_payloads = [
        str(payload) for payload in (payloads or []) if str(payload or "").strip()
    ]
    if not usable_payloads:
        status = "unreadable" if detected else "not_detected"
        return {
            "status": status,
            "status_text": status_text_for(status),
            "detected": bool(detected),
            "fields": {},
            "last4": None,
            "_signed_data": None,
            "_signature": None,
        }

    parsed = parse_qr_payloads(usable_payloads)
    qr_fields = parsed["fields"]
    if not qr_fields:
        status = "unreadable"
        return {
            "status": status,
            "status_text": status_text_for(status),
            "detected": True,
            "fields": {},
            "last4": None,
            "_signed_data": parsed.get("signed_data"),
            "_signature": parsed.get("signature"),
        }
    fields = compare_qr_fields(qr_fields, document_fields)
    if not fields:
        status = "unreadable"
        return {
            "status": status,
            "status_text": status_text_for(status),
            "detected": True,
            "fields": {},
            "last4": qr_fields.get("aadhaar_last4"),
            "_signed_data": parsed.get("signed_data"),
            "_signature": parsed.get("signature"),
        }
    mismatched = any(not item["match"] for item in fields.values())
    status = "mismatch" if mismatched else "match"
    return {
        "status": status,
        "status_text": status_text_for(status),
        "detected": True,
        "fields": fields,
        "last4": qr_fields.get("aadhaar_last4"),
        "_signed_data": parsed.get("signed_data"),
        "_signature": parsed.get("signature"),
    }


def safe_qr_fields(fields: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Return JSON-safe per-field comparisons with any Aadhaar-shaped text masked."""

    safe: dict[str, dict[str, Any]] = {}
    for name, item in (fields or {}).items():
        if not isinstance(item, Mapping):
            continue
        qr_value = item.get("qr")
        document_value = item.get("document")
        if isinstance(qr_value, str):
            qr_value = redact_text(qr_value)
        if isinstance(document_value, str):
            document_value = redact_text(document_value)
        safe[str(name)] = {
            "qr": qr_value,
            "document": document_value,
            "match": bool(item.get("match")),
        }
    return safe


def is_allowed_qr_status(text: str | None) -> bool:
    return text in QR_SIGNATURE_STATUS_TEXTS


__all__ = [
    "assess_qr",
    "compare_qr_fields",
    "is_allowed_qr_status",
    "parse_qr_payloads",
    "safe_qr_fields",
]
