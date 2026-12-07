# SPDX-License-Identifier: LGPL-2.1-or-later
"""The encrypted ``.foamcad`` container (FoamMesh hand-off spec 4.0, F10): the Python side.

FoamCAD's core writes and reads the container (``src/App/Document.cpp``); this module is the same format in Python,
for the tests, for the runtime check that reads a saved file back, and for any FoamCAD code that must look inside a
saved document (``open_document_zip``). FoamMesh's reader is built the same way (``foammesh_file.py``), so the two
can share code.

The format::

    offset  size  field
    0       8     magic        b"FOAMCAD\\0"           (not "PK": archive tools do not recognise it)
    8       2     container    1                      uint16, little-endian
    10      2     flags        bit 0 = has a FoamMesh/ section
    12      4     keyId        which content key      uint32, little-endian
    16      12    nonce        random per save
    28      n     ciphertext   AES-256-GCM of the inner zip
    28+n    16    tag          GCM tag; the 28 header bytes are the associated data

One AES-256-GCM pass: a changed byte anywhere, in the header or the content, fails the tag and the file is refused.
A file that starts with ``PK`` is a ``.foamcad`` from before the container: it is a plain zip and still opens.

AES-GCM comes from ``cryptography`` when it is installed (FoamMesh uses it), otherwise from the OpenSSL that ships with
FoamCAD (``libcrypto``, through ctypes). Nothing here imports FoamCAD.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import io
import os
import secrets
import struct
import sys
import zipfile

MAGIC = b"FOAMCAD\0"
CONTAINER_VERSION = 1
KEY_KIND = "foamcad"
FLAG_HAS_FOAMMESH = 0x0001

_HEADER = struct.Struct("<8sHHI12s")
HEADER_BYTES = _HEADER.size  # 28
TAG_BYTES = 16
NONCE_BYTES = 12
ZIP_MAGIC = b"PK"

DAMAGED = ("This .foamcad file is damaged or was changed outside FoamCAD, so it was not opened.")


class FoamCadFileError(Exception):
    """A ``.foamcad`` that cannot be written, or was refused on reading.

    ``code`` is stable for callers and tests; the message is for a person.
    """

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# --------------------------------------------------------------------------- #
# AES-256-GCM
# --------------------------------------------------------------------------- #

_EVP_CTRL_GCM_SET_IVLEN = 0x9
_EVP_CTRL_GCM_GET_TAG = 0x10
_EVP_CTRL_GCM_SET_TAG = 0x11

_LIBCRYPTO: list = []


def _libcrypto_names() -> list[str]:
    if sys.platform == "win32":
        names = ["libcrypto-3-x64", "libcrypto-3"]
    elif sys.platform == "darwin":
        names = ["libcrypto.3.dylib"]
    else:
        names = ["libcrypto.so.3"]
    found = ctypes.util.find_library("crypto")
    if found:
        names.append(found)
    return names


def _load_libcrypto():
    if _LIBCRYPTO:
        return _LIBCRYPTO[0]
    candidates = []
    for name in _libcrypto_names():
        candidates.append(name)
        if sys.platform == "win32":
            for folder in (os.path.dirname(sys.executable), os.path.join(sys.prefix, "Library", "bin"),
                           os.path.join(sys.prefix, "DLLs")):
                candidates.append(os.path.join(folder, name + ".dll"))
    for candidate in candidates:
        try:
            lib = ctypes.CDLL(candidate)
            lib.EVP_aes_256_gcm  # noqa: B018 - the symbol is the test
        except (OSError, AttributeError):
            continue
        lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
        lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
        lib.EVP_aes_256_gcm.restype = ctypes.c_void_p
        for name in ("EVP_EncryptInit_ex", "EVP_DecryptInit_ex"):
            getattr(lib, name).argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_char_p, ctypes.c_char_p]
        for name in ("EVP_EncryptUpdate", "EVP_DecryptUpdate"):
            getattr(lib, name).argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int),
                                           ctypes.c_char_p, ctypes.c_int]
        for name in ("EVP_EncryptFinal_ex", "EVP_DecryptFinal_ex"):
            getattr(lib, name).argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        lib.EVP_CIPHER_CTX_ctrl.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        _LIBCRYPTO.append(lib)
        return lib
    raise FoamCadFileError("no_aes", "AES-GCM is not available: neither the cryptography package nor "
                                     "OpenSSL's libcrypto could be loaded.")


def _cryptography():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: PLC0415
    except ImportError:
        return None
    return AESGCM


def _ossl_gcm(encrypt: bool, key: bytes, nonce: bytes, data: bytes, aad: bytes, tag: bytes = b"") -> bytes:
    lib = _load_libcrypto()
    ctx = lib.EVP_CIPHER_CTX_new()
    if not ctx:
        raise FoamCadFileError("no_aes", "OpenSSL could not make a cipher context.")
    try:
        init = lib.EVP_EncryptInit_ex if encrypt else lib.EVP_DecryptInit_ex
        update = lib.EVP_EncryptUpdate if encrypt else lib.EVP_DecryptUpdate
        final = lib.EVP_EncryptFinal_ex if encrypt else lib.EVP_DecryptFinal_ex
        ok = init(ctx, lib.EVP_aes_256_gcm(), None, None, None) == 1
        ok = ok and lib.EVP_CIPHER_CTX_ctrl(ctx, _EVP_CTRL_GCM_SET_IVLEN, len(nonce), None) == 1
        ok = ok and init(ctx, None, None, key, nonce) == 1
        out_len = ctypes.c_int(0)
        if ok and aad:
            ok = update(ctx, None, ctypes.byref(out_len), aad, len(aad)) == 1
        out = ctypes.create_string_buffer(len(data) + 16)
        written = 0
        if ok and data:
            ok = update(ctx, out, ctypes.byref(out_len), data, len(data)) == 1
            written = out_len.value
        if not ok:
            raise FoamCadFileError("no_aes", "OpenSSL refused the AES-GCM parameters.")
        if not encrypt:
            tag_buffer = ctypes.create_string_buffer(bytes(tag), TAG_BYTES)
            if lib.EVP_CIPHER_CTX_ctrl(ctx, _EVP_CTRL_GCM_SET_TAG, TAG_BYTES, tag_buffer) != 1:
                raise FoamCadFileError("damaged", DAMAGED)
        tail = ctypes.create_string_buffer(16)
        if final(ctx, tail, ctypes.byref(out_len)) != 1:
            raise FoamCadFileError("damaged", DAMAGED)
        result = out.raw[:written] + tail.raw[:out_len.value]
        if encrypt:
            tag_buffer = ctypes.create_string_buffer(TAG_BYTES)
            if lib.EVP_CIPHER_CTX_ctrl(ctx, _EVP_CTRL_GCM_GET_TAG, TAG_BYTES, tag_buffer) != 1:
                raise FoamCadFileError("no_aes", "OpenSSL gave no GCM tag.")
            result += tag_buffer.raw
        return result
    finally:
        lib.EVP_CIPHER_CTX_free(ctx)


def gcm_encrypt(key: bytes, nonce: bytes, plain: bytes, aad: bytes) -> bytes:
    """Ciphertext followed by the 16-byte tag."""
    aesgcm = _cryptography()
    if aesgcm is not None:
        return aesgcm(key).encrypt(nonce, plain, aad)
    return _ossl_gcm(True, key, nonce, plain, aad)


def gcm_decrypt(key: bytes, nonce: bytes, sealed: bytes, aad: bytes) -> bytes:
    """The plaintext of ciphertext+tag; ``FoamCadFileError('damaged')`` when the tag fails."""
    if len(sealed) < TAG_BYTES:
        raise FoamCadFileError("damaged", DAMAGED)
    aesgcm = _cryptography()
    if aesgcm is not None:
        try:
            return aesgcm(key).decrypt(nonce, sealed, aad)
        except Exception as error:  # noqa: BLE001 - InvalidTag
            raise FoamCadFileError("damaged", DAMAGED) from error
    return _ossl_gcm(False, key, nonce, sealed[:-TAG_BYTES], aad, sealed[-TAG_BYTES:])


# --------------------------------------------------------------------------- #
# The container
# --------------------------------------------------------------------------- #

def _keys(keys=None) -> dict[int, bytes]:
    if keys is not None:
        return dict(keys)
    from .foammesh_content_keys import content_keys  # noqa: PLC0415

    return content_keys(KEY_KIND)


def _write_key_id(key_id=None) -> int:
    if key_id is not None:
        return int(key_id)
    from .foammesh_content_keys import write_key_id  # noqa: PLC0415

    return write_key_id(KEY_KIND)


def header(flags: int, key_id: int, nonce: bytes) -> bytes:
    if len(nonce) != NONCE_BYTES:
        raise FoamCadFileError("bad_nonce", "A container nonce is 12 bytes.")
    return _HEADER.pack(MAGIC, CONTAINER_VERSION, int(flags) & 0xFFFF, int(key_id), nonce)


def seal(inner_zip: bytes, *, flags: int = 0, keys=None, key_id=None, nonce: bytes | None = None) -> bytes:
    """The container bytes holding *inner_zip*."""
    table = _keys(keys)
    key_id = _write_key_id(key_id)
    if key_id not in table:
        raise FoamCadFileError("unknown_key", f"No content key has the id {key_id}.")
    head = header(flags, key_id, nonce if nonce is not None else secrets.token_bytes(NONCE_BYTES))
    return head + gcm_encrypt(table[key_id], head[16:28], inner_zip, head)


def parse_header(data: bytes) -> dict:
    """``{version, flags, key_id, nonce}`` of a container's first bytes, or a refusal."""
    if len(data) < HEADER_BYTES or data[:8] != MAGIC:
        raise FoamCadFileError("not_a_foamcad_file", "This is not a FoamCAD document (.foamcad).")
    _magic, version, flags, key_id, nonce = _HEADER.unpack(data[:HEADER_BYTES])
    return {"version": version, "flags": flags, "key_id": key_id, "nonce": nonce}


def unseal(data: bytes, *, keys=None) -> tuple[bytes, int]:
    """``(inner zip, flags)`` of container bytes; refuses a wrong, unknown or changed file, never a part of one."""
    head = parse_header(data)
    if head["version"] != CONTAINER_VERSION:
        raise FoamCadFileError(
            "unsupported_container",
            f"This .foamcad was written in container version {head['version']}; this FoamCAD reads version "
            f"{CONTAINER_VERSION}. Open it with a newer FoamCAD.")
    table = _keys(keys)
    if head["key_id"] not in table:
        raise FoamCadFileError(
            "unknown_key", f"This .foamcad was written with content key {head['key_id']}, which this FoamCAD does "
                           f"not have. Open it with a newer FoamCAD.")
    if len(data) < HEADER_BYTES + TAG_BYTES:
        raise FoamCadFileError("damaged", DAMAGED)
    plain = gcm_decrypt(table[head["key_id"]], head["nonce"], data[HEADER_BYTES:], data[:HEADER_BYTES])
    return plain, head["flags"]


def kind_of_bytes(first: bytes) -> str:
    """``container``, ``legacy_zip`` (a plain zip from before the container) or ``unknown``."""
    if first[:8] == MAGIC:
        return "container"
    if first[:2] == ZIP_MAGIC:
        return "legacy_zip"
    return "unknown"


def kind_of_file(path) -> str:
    try:
        with open(path, "rb") as handle:
            return kind_of_bytes(handle.read(8))
    except OSError:
        return "unknown"


def read_document_bytes(path, *, keys=None) -> bytes:
    """The inner zip of the document at *path*: decrypted for a container, as it is for a legacy zip."""
    with open(path, "rb") as handle:
        data = handle.read()
    kind = kind_of_bytes(data)
    if kind == "container":
        return unseal(data, keys=keys)[0]
    if kind == "legacy_zip":
        return data
    raise FoamCadFileError("not_a_foamcad_file", f"{os.path.basename(str(path))} is not a FoamCAD document.")


def open_document_zip(path, *, keys=None) -> zipfile.ZipFile:
    """A ``zipfile.ZipFile`` over the document at *path*, container or legacy zip alike (read only)."""
    try:
        return zipfile.ZipFile(io.BytesIO(read_document_bytes(path, keys=keys)))
    except zipfile.BadZipFile as error:
        raise FoamCadFileError("damaged", DAMAGED) from error


def write_document_bytes(path, inner_zip: bytes, *, flags: int = 0, keys=None, key_id=None) -> None:
    """Write *inner_zip* to *path* as a container, through a temporary name (never a part-written file)."""
    temporary = f"{path}.writing"
    try:
        with open(temporary, "wb") as handle:
            handle.write(seal(inner_zip, flags=flags, keys=keys, key_id=key_id))
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)



def append_to_document(path, entries: dict, *, keys=None) -> None:
    """Add ``{name: bytes}`` to the document at *path*: appended to a plain zip as before; for a container the inner
    zip gets them and is sealed again with the same flags (appending to the encrypted bytes would break the file)."""
    if kind_of_file(path) != "container":
        with zipfile.ZipFile(path, "a", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        return
    with open(path, "rb") as handle:
        inner, flags = unseal(handle.read(), keys=keys)
    buffer = io.BytesIO(inner)
    with zipfile.ZipFile(buffer, "a", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    write_document_bytes(path, buffer.getvalue(), flags=flags, keys=keys)


def seal_like(plain_path, original, *, keys=None) -> bool:
    """When *original* is a container, seal the plain zip at *plain_path* in place with its flags, so a rewritten copy
    of an encrypted document stays encrypted. Returns True when it sealed."""
    if kind_of_file(original) != "container":
        return False
    with open(original, "rb") as handle:
        flags = parse_header(handle.read(HEADER_BYTES))["flags"]
    with open(plain_path, "rb") as handle:
        inner = handle.read()
    write_document_bytes(plain_path, inner, flags=flags, keys=keys)
    return True

__all__ = ["MAGIC", "CONTAINER_VERSION", "FLAG_HAS_FOAMMESH", "HEADER_BYTES", "TAG_BYTES", "DAMAGED",
           "FoamCadFileError", "gcm_encrypt", "gcm_decrypt", "header", "seal", "unseal", "parse_header",
           "kind_of_bytes", "kind_of_file", "read_document_bytes", "open_document_zip", "write_document_bytes",
           "append_to_document", "seal_like"]
