import base64
import json
import os
import shutil
import struct
from typing import Dict, Tuple

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"BEREAV01"
DEFAULT_SCRYPT_N = 2 ** 16
DEFAULT_SCRYPT_R = 8
DEFAULT_SCRYPT_P = 1
KEY_LEN = 32
SALT_LEN = 16
NONCE_LEN = 12


class VaultError(Exception):
    pass


class InvalidPassphraseError(VaultError):
    pass


class CorruptVaultError(VaultError):
    pass


def zero_bytearray(buf: bytearray) -> None:
    if not isinstance(buf, bytearray):
        return
    for i in range(len(buf)):
        buf[i] = 0


def derive_key(
    passphrase: str,
    salt: bytes,
    n: int = DEFAULT_SCRYPT_N,
    r: int = DEFAULT_SCRYPT_R,
    p: int = DEFAULT_SCRYPT_P,
) -> bytearray:
    pw_bytes = bytearray(passphrase.encode("utf-8"))
    try:
        kdf = Scrypt(
            salt=salt,
            length=KEY_LEN,
            n=n,
            r=r,
            p=p,
            backend=default_backend(),
        )
        return bytearray(kdf.derive(bytes(pw_bytes)))
    finally:
        zero_bytearray(pw_bytes)


def encrypt_vault(
    plaintext: bytes,
    key: bytearray,
    salt: bytes,
    kdf_params: Dict[str, int],
) -> bytes:
    nonce = os.urandom(NONCE_LEN)
    header = {
        "v": 1,
        "kdf": "scrypt",
        "n": int(kdf_params["n"]),
        "r": int(kdf_params["r"]),
        "p": int(kdf_params["p"]),
        "salt": base64.b64encode(salt).decode("ascii"),
        "cipher": "aes-256-gcm",
        "nonce": base64.b64encode(nonce).decode("ascii"),
    }
    header_bytes = json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    aad = MAGIC + struct.pack(">H", len(header_bytes)) + header_bytes
    ciphertext = AESGCM(bytes(key)).encrypt(nonce, plaintext, aad)
    return aad + ciphertext


def decrypt_vault_with_passphrase(
    blob: bytes, passphrase: str
) -> Tuple[bytes, bytearray, bytes, Dict[str, int]]:
    if len(blob) < len(MAGIC) + 2 or blob[: len(MAGIC)] != MAGIC:
        raise CorruptVaultError("Unrecognized vault format.")

    pos = len(MAGIC)
    (header_len,) = struct.unpack(">H", blob[pos : pos + 2])
    pos += 2
    if len(blob) < pos + header_len + 16:
        raise CorruptVaultError("Truncated vault file.")

    aad = blob[: pos + header_len]
    header_bytes = blob[pos : pos + header_len]
    ciphertext = blob[pos + header_len :]

    try:
        header = json.loads(header_bytes.decode("utf-8"))
        if header.get("v") != 1 or header.get("kdf") != "scrypt":
            raise CorruptVaultError("Unsupported vault header version.")
        salt = base64.b64decode(header["salt"])
        nonce = base64.b64decode(header["nonce"])
        kdf_params = {
            "n": int(header["n"]),
            "r": int(header["r"]),
            "p": int(header["p"]),
        }
    except Exception as exc:
        raise CorruptVaultError("Malformed vault header.") from exc

    key = derive_key(
        passphrase,
        salt,
        n=kdf_params["n"],
        r=kdf_params["r"],
        p=kdf_params["p"],
    )
    try:
        plaintext = AESGCM(bytes(key)).decrypt(nonce, ciphertext, aad)
        return plaintext, key, salt, kdf_params
    except InvalidTag:
        zero_bytearray(key)
        raise InvalidPassphraseError("Incorrect passphrase or tampered vault.")


def atomic_write_vault(path: str, blob: bytes) -> None:
    abs_path = os.path.abspath(path)
    directory = os.path.dirname(abs_path)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass

    tmp_path = abs_path + ".tmp"
    bak_path = abs_path + ".bak"

    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            view = memoryview(blob)
            written = 0
            while written < len(blob):
                written += os.write(fd, view[written:])
            os.fsync(fd)
        finally:
            os.close(fd)

        if os.path.exists(abs_path):
            try:
                shutil.copy2(abs_path, bak_path)
                os.chmod(bak_path, 0o600)
            except OSError:
                pass

        os.replace(tmp_path, abs_path)
        os.chmod(abs_path, 0o600)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def passphrase_strength(pw: str) -> Tuple[str, int]:
    score = 0
    if len(pw) >= 8:
        score += 1
    if len(pw) >= 12:
        score += 1
    if len(pw) >= 16:
        score += 1
    classes = sum(
        [
            any(c.islower() for c in pw),
            any(c.isupper() for c in pw),
            any(c.isdigit() for c in pw),
            any(not c.isalnum() for c in pw),
        ]
    )
    if classes >= 3:
        score += 1
    labels = ["weak", "fair", "good", "strong", "very strong"]
    return labels[min(score, len(labels) - 1)], score
