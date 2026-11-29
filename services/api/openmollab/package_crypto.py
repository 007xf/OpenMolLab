"""Authenticated passphrase encryption for portable .omlp project packages (Layer 1).

Uses the audited ``cryptography`` library:
- Key derivation: ``Scrypt`` (salt=16 bytes, n=32768, r=8, p=1, dklen=32) with strict DoS bounds on decode
- Authenticated encryption: ``AES-256-GCM`` (12-byte random nonce) with canonical header AAD so any
  tampering of KDF parameters, salt, nonce, schema ID, or ciphertext fails authentication immediately.
"""
from __future__ import annotations

import base64
import binascii
import os
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .storage import ApiError, canonical, load_strict_json

ENCRYPTED_SCHEMA = "openmollab.encrypted-project/v1"
SCRYPT_N = 1 << 15  # 32768 (~32 MiB RAM, ~40 ms on Apple Silicon)
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAX_N = 1 << 18  # 262144 DoS ceiling
SCRYPT_MAX_R = 16
SCRYPT_MAX_P = 4
MIN_PASSPHRASE_LEN = 4
MAX_PASSPHRASE_LEN = 512


def is_encrypted_package(raw: bytes) -> bool:
    """Quickly detect whether raw .omlp bytes represent an encrypted project envelope."""
    try:
        doc = load_strict_json(raw)
    except ValueError:
        return False
    return isinstance(doc, dict) and doc.get("schema_id") == ENCRYPTED_SCHEMA


def _derive_key(passphrase: str, salt: bytes, *, n: int, r: int, p: int) -> bytes:
    kdf = Scrypt(salt=salt, length=32, n=n, r=r, p=p)
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_package_bytes(plaintext: bytes, passphrase: str, *, inner_schema_id: str) -> bytes:
    """Wrap canonical .omlp plaintext JSON bytes inside an authenticated AES-256-GCM + scrypt envelope."""
    pw = passphrase
    if len(pw) < MIN_PASSPHRASE_LEN or len(pw) > MAX_PASSPHRASE_LEN:
        raise ApiError(
            422,
            "INVALID_PASSPHRASE",
            f"Passphrase length must be between {MIN_PASSPHRASE_LEN} and {MAX_PASSPHRASE_LEN} characters.",
        )
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_key(pw, salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)

    header: dict[str, Any] = {
        "schema_id": ENCRYPTED_SCHEMA,
        "inner_schema_id": inner_schema_id,
        "kdf": {
            "algorithm": "scrypt",
            "salt_base64": base64.b64encode(salt).decode("ascii"),
            "n": SCRYPT_N,
            "r": SCRYPT_R,
            "p": SCRYPT_P,
            "dklen": 32,
        },
        "cipher": {
            "algorithm": "AES-256-GCM",
            "nonce_base64": base64.b64encode(nonce).decode("ascii"),
        },
    }
    aad = canonical(header).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plaintext, aad)
    envelope = {
        **header,
        "ciphertext_base64": base64.b64encode(ct).decode("ascii"),
    }
    return (canonical(envelope) + "\n").encode("utf-8")


def decrypt_package_bytes(raw: bytes, passphrase: str | None) -> tuple[bytes, dict[str, Any]]:
    """Decrypt and authenticate an ``openmollab.encrypted-project/v1`` envelope.

    Raises:
        ApiError(401, "PACKAGE_PASSPHRASE_REQUIRED") if encrypted and no passphrase was supplied.
        ApiError(422, "PACKAGE_DECRYPTION_FAILED") on wrong passphrase, tampered header, or tampered ciphertext.
    """
    try:
        doc = load_strict_json(raw)
    except ValueError:
        raise ApiError(422, "INVALID_PROJECT_PACKAGE", "Invalid JSON in encrypted project package.") from None

    if not isinstance(doc, dict) or doc.get("schema_id") != ENCRYPTED_SCHEMA:
        raise ApiError(422, "INVALID_PROJECT_PACKAGE", "Not an encrypted OpenMolLab project package.")

    if not passphrase:
        raise ApiError(
            401,
            "PACKAGE_PASSPHRASE_REQUIRED",
            "This project package is encrypted; supply its passphrase to preview or import.",
        )

    try:
        kdf_info = doc["kdf"]
        cipher_info = doc["cipher"]
        inner_schema = doc["inner_schema_id"]
        ct_b64 = doc["ciphertext_base64"]
        if (
            not isinstance(kdf_info, dict)
            or not isinstance(cipher_info, dict)
            or not isinstance(inner_schema, str)
            or not isinstance(ct_b64, str)
            or kdf_info.get("algorithm") != "scrypt"
            or cipher_info.get("algorithm") != "AES-256-GCM"
        ):
            raise ValueError("Unsupported encryption header")

        n_val = int(kdf_info["n"])
        r_val = int(kdf_info["r"])
        p_val = int(kdf_info["p"])
        dklen = int(kdf_info["dklen"])
        if (
            dklen != 32
            or n_val < 1024
            or n_val > SCRYPT_MAX_N
            or (n_val & (n_val - 1)) != 0
            or not (1 <= r_val <= SCRYPT_MAX_R)
            or not (1 <= p_val <= SCRYPT_MAX_P)
        ):
            raise ValueError("Unsupported scrypt parameters")

        salt = base64.b64decode(kdf_info["salt_base64"], validate=True)
        nonce = base64.b64decode(cipher_info["nonce_base64"], validate=True)
        ct = base64.b64decode(ct_b64, validate=True)
        if len(salt) != 16 or len(nonce) != 12 or len(ct) < 17:
            raise ValueError("Malformed binary crypto field lengths")

        header = {
            "schema_id": ENCRYPTED_SCHEMA,
            "inner_schema_id": inner_schema,
            "kdf": kdf_info,
            "cipher": cipher_info,
        }
        aad = canonical(header).encode("utf-8")
        key = _derive_key(passphrase, salt, n=n_val, r=r_val, p=p_val)
        plaintext = AESGCM(key).decrypt(nonce, ct, aad)
    except InvalidTag:
        raise ApiError(
            422,
            "PACKAGE_DECRYPTION_FAILED",
            "Incorrect passphrase or tampered/corrupted encrypted project package.",
        ) from None
    except (KeyError, ValueError, TypeError, binascii.Error):
        raise ApiError(
            422,
            "PACKAGE_DECRYPTION_FAILED",
            "Malformed or tampered encrypted project package envelope.",
        ) from None

    meta = {
        "encrypted": True,
        "encryption_schema": ENCRYPTED_SCHEMA,
        "kdf": "scrypt",
        "cipher": "AES-256-GCM",
        "inner_schema_id": inner_schema,
    }
    return plaintext, meta
