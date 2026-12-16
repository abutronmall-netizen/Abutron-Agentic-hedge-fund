"""Canonical JSON serialization and Ed25519 manifest signing/verification."""
from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timedelta, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from .codes import SafetyLimitSubCode
from .models import RiskPolicyManifest, SignedRiskPolicyManifest


def canonical_manifest_bytes(manifest: RiskPolicyManifest) -> bytes:
    """Deterministic UTF-8 JSON bytes for signing and hashing."""
    payload = manifest.model_dump(mode="json")
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def manifest_sha256(manifest: RiskPolicyManifest) -> str:
    return hashlib.sha256(canonical_manifest_bytes(manifest)).hexdigest()


def public_key_id(public_key_pem: bytes) -> str:
    public_key = serialization.load_pem_public_key(public_key_pem)
    if not isinstance(public_key, Ed25519PublicKey):
        raise ValueError("Expected an Ed25519 public key")
    raw = public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return f"ed25519-{hashlib.sha256(raw).hexdigest()[:16]}"


def generate_ed25519_keypair() -> tuple[bytes, bytes, str]:
    """Generate a fresh Ed25519 keypair: ``(private_pem, public_pem, key_id)``."""
    private_key = Ed25519PrivateKey.generate()
    private_pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem, public_key_id(public_pem)


def sign_manifest(
    manifest: RiskPolicyManifest,
    private_key_pem: bytes,
    key_id: str | None = None,
) -> SignedRiskPolicyManifest:
    private_key = serialization.load_pem_private_key(private_key_pem, password=None)
    if not isinstance(private_key, Ed25519PrivateKey):
        raise ValueError("Expected an Ed25519 private key")
    derived_public_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    resolved_key_id = key_id or public_key_id(derived_public_pem)
    raw = canonical_manifest_bytes(manifest)
    digest = hashlib.sha256(raw).hexdigest()
    signature = private_key.sign(raw)
    return SignedRiskPolicyManifest(
        manifest=manifest,
        algorithm="ed25519",
        key_id=resolved_key_id,
        payload_sha256=digest,
        signature_b64=base64.b64encode(signature).decode("ascii"),
    )


def verify_manifest(
    signed: SignedRiskPolicyManifest,
    trusted_public_keys: dict[str, bytes],
    *,
    now: datetime | None = None,
    min_policy_seq: int = 0,
    max_clock_skew_seconds: int = 5,
) -> tuple[bool, SafetyLimitSubCode | None, str]:
    """Verify Ed25519 signature, payload digest, validity window, and monotonic sequence."""
    checked_at = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
    if not trusted_public_keys or signed.key_id not in trusted_public_keys:
        return False, SafetyLimitSubCode.ERR_POLICY_SIGNATURE_INVALID, f"Untrusted or unknown signing key_id: {signed.key_id}"

    raw = canonical_manifest_bytes(signed.manifest)
    expected_digest = hashlib.sha256(raw).hexdigest()
    if signed.payload_sha256 != expected_digest:
        return False, SafetyLimitSubCode.ERR_POLICY_SIGNATURE_INVALID, "Manifest payload_sha256 does not match canonical payload"

    try:
        public_key = serialization.load_pem_public_key(trusted_public_keys[signed.key_id])
        if not isinstance(public_key, Ed25519PublicKey):
            return False, SafetyLimitSubCode.ERR_POLICY_SIGNATURE_INVALID, "Configured key is not Ed25519"
        signature = base64.b64decode(signed.signature_b64.encode("ascii"), validate=True)
        public_key.verify(signature, raw)
    except (ValueError, TypeError, InvalidSignature):
        return False, SafetyLimitSubCode.ERR_POLICY_SIGNATURE_INVALID, "Ed25519 signature verification failed"

    skew = timedelta(seconds=max(0, max_clock_skew_seconds))
    if checked_at + skew < signed.manifest.issued_at:
        return False, SafetyLimitSubCode.ERR_POLICY_EXPIRED, "Risk policy manifest is not yet valid"
    if checked_at - skew > signed.manifest.expires_at:
        return False, SafetyLimitSubCode.ERR_POLICY_EXPIRED, "Risk policy manifest has expired"

    if signed.manifest.policy_seq < min_policy_seq:
        return (
            False,
            SafetyLimitSubCode.ERR_POLICY_ROLLBACK,
            f"Manifest policy_seq {signed.manifest.policy_seq} is older than minimum accepted {min_policy_seq}",
        )

    return True, None, "Policy signature, expiry, and sequence verified"
