"""
AYUSHBridge Cryptographic Data Vault & Field-Level Encryption
Provides AES-256-GCM authenticated encryption for sensitive healthcare data:
- Patient Identifiers & ABHA Records (PHI)
- Consultation Clinical Diagnostic Notes
- Access Emails & Credentials
- AI Assistant Conversation Transcripts
"""

import base64
import hashlib
import hmac
import os
import secrets
from typing import Optional
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from backend.config import settings

_STATIC_SALT_V2 = b"ayushbridge-aes256gcm-vault-v2"
_CACHED_SECRET_SRC: Optional[str] = None
_CACHED_KEY_V2: Optional[bytes] = None


def _get_encryption_secret() -> str:
    env_val = (os.environ.get("AYUSH_ENCRYPTION_KEY") or "").strip()
    if env_val and not env_val.startswith(("CHANGE_ME", "<", "your-")):
        return env_val
    return settings.ENCRYPTION_KEY


def get_master_gcm_key() -> bytes:
    """Derive a cached 256-bit AES-GCM key once per process from configured ENCRYPTION_KEY."""
    global _CACHED_SECRET_SRC, _CACHED_KEY_V2
    secret_src = _get_encryption_secret()
    if _CACHED_KEY_V2 is None or _CACHED_SECRET_SRC != secret_src:
        _CACHED_KEY_V2 = hashlib.pbkdf2_hmac(
            "sha256",
            secret_src.encode("utf-8"),
            _STATIC_SALT_V2,
            iterations=100_000,
            dklen=32,
        )
        _CACHED_SECRET_SRC = secret_src
    return _CACHED_KEY_V2


def get_derived_vault_key(salt: bytes = b"ayushbridge_kdf_salt") -> bytes:
    """Legacy helper kept for decrypting existing enc:v1 envelopes."""
    return hashlib.pbkdf2_hmac(
        "sha256",
        _get_encryption_secret().encode("utf-8"),
        salt,
        iterations=100_000,
        dklen=32,
    )


def generate_new_encryption_key() -> str:
    """Generates a high-entropy 256-bit base64-encoded key suitable for .env."""
    return base64.b64encode(secrets.token_bytes(32)).decode("utf-8")


def encrypt_field(plaintext: str, key_override: Optional[bytes] = None) -> str:
    """
    Encrypt sensitive text using AES-256-GCM with a random 12-byte nonce per field.
    Returns format: 'enc:v2:gcm:<urlsafe-base64(nonce + ciphertext)>'
    """
    if not plaintext:
        return ""
    if plaintext.startswith(("enc:v2:gcm:", "enc:v1:")):
        return plaintext

    key = key_override or get_master_gcm_key()
    aesgcm = AESGCM(key)
    nonce = secrets.token_bytes(12)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)
    payload_b64 = base64.urlsafe_b64encode(nonce + ciphertext).decode("utf-8")
    return f"enc:v2:gcm:{payload_b64}"


def decrypt_field(ciphertext: str, key_override: Optional[bytes] = None) -> str:
    """
    Decrypts strings created by encrypt_field ('enc:v2:gcm:' or legacy 'enc:v1:*').
    Unencrypted legacy strings are returned untouched for transparent migration.
    """
    if not ciphertext or not isinstance(ciphertext, str):
        return ciphertext or ""

    if ciphertext.startswith("enc:v2:gcm:"):
        payload_b64 = ciphertext.split(":", 3)[3]
        try:
            envelope = base64.urlsafe_b64decode(payload_b64.encode("utf-8"))
            nonce = envelope[:12]
            cipher_bytes = envelope[12:]
            key = key_override or get_master_gcm_key()
            return AESGCM(key).decrypt(nonce, cipher_bytes, None).decode("utf-8")
        except Exception:
            return "[Decryption Error: Invalid Key or Corrupted Ciphertext]"

    if not ciphertext.startswith("enc:v1:"):
        return ciphertext

    parts = ciphertext.split(":", 3)
    if len(parts) != 4:
        return ciphertext
    mode, payload_b64 = parts[2], parts[3]

    try:
        envelope = base64.urlsafe_b64decode(payload_b64.encode("utf-8"))
    except Exception:
        return ciphertext

    if mode == "gcm":
        try:
            salt = envelope[:16]
            nonce = envelope[16:28]
            cipher_bytes = envelope[28:]
            key = key_override or get_derived_vault_key(salt)
            return AESGCM(key).decrypt(nonce, cipher_bytes, None).decode("utf-8")
        except Exception:
            return "[Decryption Error: Invalid Key or Corrupted Ciphertext]"

    if mode == "hmac":
        try:
            salt = envelope[:16]
            nonce = envelope[16:32]
            tag = envelope[32:64]
            cipher_bytes = envelope[64:]
            key = key_override or get_derived_vault_key(salt)
            expected_tag = hmac.new(key, salt + nonce + cipher_bytes, hashlib.sha256).digest()
            if not hmac.compare_digest(tag, expected_tag):
                return "[Decryption Error: Authentication Tag Mismatch]"
            keystream = bytearray()
            counter = 0
            while len(keystream) < len(cipher_bytes):
                block = hmac.new(key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
                keystream.extend(block)
                counter += 1
            plain_bytes = bytes(b ^ k for b, k in zip(cipher_bytes, keystream[:len(cipher_bytes)]))
            return plain_bytes.decode("utf-8")
        except Exception:
            return "[Decryption Error: Failed to unpack envelope]"

    return ciphertext


def mask_sensitive_pii(text: str, mask_type: str = "general") -> str:
    """Masks Personally Identifiable Information (PII) for safe display."""
    if not text:
        return ""
    if text.startswith(("enc:v2:gcm:", "enc:v1:")):
        text = decrypt_field(text)
    text = text.strip()

    if mask_type == "abha":
        digits = text.replace("-", "")
        if len(digits) >= 14:
            return f"{digits[:2]}-XXXX-XXXX-{digits[-4:]}"
        return text[:2] + "****" + text[-2:] if len(text) > 4 else "****"

    if mask_type == "email":
        if "@" in text:
            user_part, domain = text.split("@", 1)
            masked_user = (user_part[0] + "***") if len(user_part) <= 2 else (user_part[0] + "***" + user_part[-1])
            return f"{masked_user}@{domain}"
        return text

    if mask_type == "phone":
        return text[:3] + "XXXXXX" + text[-2:] if len(text) >= 10 else "XXXXXXXXXX"

    if len(text) <= 4:
        return "****"
    return text[0] + ("*" * (len(text) - 2)) + text[-1]
