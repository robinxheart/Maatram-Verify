"""Offline QR signature verification adapter.

Verification runs only when a public certificate or public key path is provided
through ``QR_SIGNATURE_CERT_PATH`` (alias ``AADHAAR_QR_CERT_PATH``). Without a
configured path, or whenever verification cannot be completed, the status is
exactly ``Signature not verifiable offline``. ``Signature valid`` is returned
only after the configured key actually verifies the signature.

No QR payload, signature or certificate contents are ever logged or returned.
"""

from __future__ import annotations

import base64
import binascii
import re
from pathlib import Path
from typing import Any

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import (
    dsa,
    ec,
    ed25519,
    padding,
    rsa,
)

from app.core.config import get_settings
from app.validators.aadhaar import (
    SIGNATURE_STATUS_NOT_VERIFIABLE,
    SIGNATURE_STATUS_VALID,
)

SIGNATURE_STATUS_VALID_CODE = "valid"
SIGNATURE_STATUS_NOT_VERIFIABLE_CODE = "not_verifiable"

_HASH_ALGORITHMS = (
    hashes.SHA256(),
    hashes.SHA384(),
    hashes.SHA512(),
    hashes.SHA1(),
)


def configured_cert_path() -> str | None:
    """Return the configured certificate path, if any."""

    value = get_settings().qr_signature_cert_path
    if value is None:
        return None
    cleaned = str(value).strip()
    return cleaned or None


def _load_public_key(path: str):
    source = Path(path)
    if not source.is_file():
        return None
    try:
        data = source.read_bytes()
    except OSError:
        return None
    if not data.strip():
        return None

    for loader in (
        x509.load_pem_x509_certificate,
        x509.load_der_x509_certificate,
    ):
        try:
            certificate = loader(data)
            return certificate.public_key()
        except Exception:  # noqa: BLE001 - wrong encoding simply falls through
            continue

    for loader in (
        serialization.load_pem_public_key,
        serialization.load_der_public_key,
    ):
        try:
            return loader(data)
        except Exception:  # noqa: BLE001 - invalid key means not verifiable
            continue
    return None


def _signed_bytes(signed_data: Any) -> bytes | None:
    if signed_data is None:
        return None
    if isinstance(signed_data, (bytes, bytearray)):
        data = bytes(signed_data)
        return data or None
    text = str(signed_data)
    if not text.strip():
        return None
    # Preserve the exact signed string; never strip bytes that a signature covers.
    return text.encode("utf-8")


def _signature_bytes(signature: Any) -> bytes | None:
    if signature is None:
        return None
    if isinstance(signature, (bytes, bytearray)):
        data = bytes(signature)
        return data or None
    text = str(signature).strip()
    if not text:
        return None
    if text.startswith("0x"):
        try:
            return bytes.fromhex(text[2:])
        except ValueError:
            return None
    compact = re.sub(r"\s+", "", text)
    if not compact:
        return None
    if len(compact) % 2 == 0 and re.fullmatch(r"[0-9A-Fa-f]+", compact):
        try:
            raw = bytes.fromhex(compact)
            if raw:
                return raw
        except ValueError:
            pass
    try:
        raw = base64.b64decode(compact + "=" * (-len(compact) % 4), validate=True)
        if raw:
            return raw
    except (binascii.Error, ValueError):
        pass
    return None


def _verify(public_key: Any, signature: bytes, data: bytes) -> bool:
    try:
        if isinstance(public_key, rsa.RSAPublicKey):
            for hash_algorithm in _HASH_ALGORITHMS:
                try:
                    public_key.verify(
                        signature,
                        data,
                        padding.PKCS1v15(),
                        hash_algorithm,
                    )
                    return True
                except Exception:  # noqa: BLE001 - try the next algorithm
                    continue
                try:
                    public_key.verify(
                        signature,
                        data,
                        padding.PSS(
                            mgf=padding.MGF1(hash_algorithm),
                            salt_length=padding.PSS.AUTO,
                        ),
                        hash_algorithm,
                    )
                    return True
                except Exception:  # noqa: BLE001 - try the next algorithm
                    continue
            return False
        if isinstance(public_key, ec.EllipticCurvePublicKey):
            for hash_algorithm in _HASH_ALGORITHMS:
                try:
                    public_key.verify(signature, data, ec.ECDSA(hash_algorithm))
                    return True
                except Exception:  # noqa: BLE001 - try the next algorithm
                    continue
            return False
        if isinstance(public_key, ed25519.Ed25519PublicKey):
            try:
                public_key.verify(signature, data)
                return True
            except Exception:  # noqa: BLE001 - invalid signature
                return False
        if isinstance(public_key, dsa.DSAPublicKey):
            for hash_algorithm in _HASH_ALGORITHMS:
                try:
                    public_key.verify(signature, data, hash_algorithm)
                    return True
                except Exception:  # noqa: BLE001 - try the next algorithm
                    continue
            return False
    except Exception:  # noqa: BLE001 - defensive: never break a run
        return False
    return False


def verify_qr_signature(
    signed_data: Any,
    signature: Any,
    *,
    cert_path: str | None = None,
) -> dict[str, Any]:
    """Verify an offline QR signature only when a certificate is configured."""

    try:
        path = cert_path if cert_path is not None else configured_cert_path()
    except Exception:  # noqa: BLE001 - missing settings means not configured
        path = None
    path = str(path).strip() if path else None
    result: dict[str, Any] = {
        "status": SIGNATURE_STATUS_NOT_VERIFIABLE_CODE,
        "status_text": SIGNATURE_STATUS_NOT_VERIFIABLE,
        "verified": False,
        "certificate_configured": bool(path),
    }
    if not path:
        return result

    public_key = _load_public_key(path)
    if public_key is None:
        return result
    data = _signed_bytes(signed_data)
    raw_signature = _signature_bytes(signature)
    if not data or not raw_signature:
        return result
    if not _verify(public_key, raw_signature, data):
        return result
    result.update(
        {
            "status": SIGNATURE_STATUS_VALID_CODE,
            "status_text": SIGNATURE_STATUS_VALID,
            "verified": True,
        }
    )
    return result


__all__ = [
    "SIGNATURE_STATUS_NOT_VERIFIABLE_CODE",
    "SIGNATURE_STATUS_VALID_CODE",
    "configured_cert_path",
    "verify_qr_signature",
]
