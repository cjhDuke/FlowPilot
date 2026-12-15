"""Windows DPAPI protected API key storage for provider profiles."""

from __future__ import annotations

import ctypes
import secrets
import sqlite3
from ctypes import wintypes

from providers import Connection


class KeyStoreError(RuntimeError):
    """Raised when secure key storage is unavailable or invalid."""


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _blob(data: bytes) -> tuple[_DataBlob, object]:
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def _entropy(profile_id: str, protocol: str, base_url: str) -> bytes:
    return "\0".join((profile_id, protocol, base_url)).encode("utf-8")


def _protect(data: bytes, entropy: bytes) -> bytes:
    if __import__("os").name != "nt":
        raise KeyStoreError("Windows DPAPI is required for API key storage.")
    source, source_buffer = _blob(data)
    optional, entropy_buffer = _blob(entropy)
    output = _DataBlob()
    kernel = None
    try:
        crypt = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        ok = crypt.CryptProtectData(ctypes.byref(source), None, ctypes.byref(optional), None, None,
                                    0x1, ctypes.byref(output))
        if not ok:
            raise KeyStoreError("Windows DPAPI could not encrypt the API key.")
        return ctypes.string_at(output.pbData, output.cbData)
    except KeyStoreError:
        raise
    except Exception as exc:
        raise KeyStoreError("Windows DPAPI could not encrypt the API key.") from exc
    finally:
        if kernel is not None and output.pbData:
            kernel.LocalFree(output.pbData)


def _unprotect(data: bytes, entropy: bytes) -> bytes:
    if __import__("os").name != "nt":
        raise KeyStoreError("Windows DPAPI is required for API key storage.")
    source, source_buffer = _blob(data)
    optional, entropy_buffer = _blob(entropy)
    output = _DataBlob()
    kernel = None
    try:
        crypt = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        ok = crypt.CryptUnprotectData(ctypes.byref(source), None, ctypes.byref(optional), None, None,
                                      0x1, ctypes.byref(output))
        if not ok:
            raise KeyStoreError("Windows DPAPI could not decrypt the API key.")
        return ctypes.string_at(output.pbData, output.cbData)
    except KeyStoreError:
        raise
    except Exception as exc:
        raise KeyStoreError("Windows DPAPI could not decrypt the API key.") from exc
    finally:
        if kernel is not None and output.pbData:
            kernel.LocalFree(output.pbData)


def protect_secret(value: str, purpose: str) -> bytes:
    """Encrypt a local secret with Windows DPAPI under a domain-separated purpose."""
    if not isinstance(value, str) or not value:
        raise KeyStoreError("A non-empty secret is required.")
    if not isinstance(purpose, str) or not purpose:
        raise KeyStoreError("A non-empty purpose is required.")
    return _protect(value.encode("utf-8"), ("flowpilot:" + purpose).encode("utf-8"))


def unprotect_secret(ciphertext: bytes, purpose: str) -> str:
    """Decrypt a local DPAPI secret bound to its purpose."""
    if not isinstance(ciphertext, bytes) or not ciphertext:
        raise KeyStoreError("Stored secret is invalid.")
    if not isinstance(purpose, str) or not purpose:
        raise KeyStoreError("A non-empty purpose is required.")
    try:
        return _unprotect(ciphertext, ("flowpilot:" + purpose).encode("utf-8")).decode("utf-8")
    except (UnicodeError, ValueError) as exc:
        raise KeyStoreError("Stored secret is invalid or corrupted.") from exc


def init(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS api_keys (
        id TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE, protocol TEXT NOT NULL,
        base_url TEXT NOT NULL, ciphertext BLOB NOT NULL
    )""")


def save(conn: sqlite3.Connection, profile_id: str, connection: Connection, key: str) -> str:
    if not isinstance(connection, Connection) or not isinstance(profile_id, str) or not profile_id:
        raise KeyStoreError("A valid profile ID and provider connection are required.")
    if not isinstance(key, str) or not key:
        raise KeyStoreError("A non-empty API key is required.")
    token = "fpkey_" + secrets.token_hex(32)
    aad = _entropy(profile_id, connection.protocol, connection.base_url)
    ciphertext = _protect(key.encode("utf-8"), aad)
    try:
        conn.execute("DELETE FROM api_keys WHERE id=?", (profile_id,))
        conn.execute("INSERT INTO api_keys(id,token,protocol,base_url,ciphertext) VALUES(?,?,?,?,?)",
                     (profile_id, token, connection.protocol, connection.base_url, ciphertext))
    except sqlite3.Error as exc:
        raise KeyStoreError("Could not store the encrypted API key.") from exc
    return token


def list_keys(conn: sqlite3.Connection) -> dict:
    try:
        rows = conn.execute("SELECT id,token,base_url,protocol FROM api_keys").fetchall()
    except sqlite3.Error as exc:
        raise KeyStoreError("Could not list stored API keys.") from exc
    return {row[0]: {"token": row[1], "base_url": row[2], "protocol": row[3]} for row in rows}


def resolve(conn: sqlite3.Connection, token: str, connection: Connection) -> str:
    if not isinstance(connection, Connection):
        raise KeyStoreError("A valid provider connection is required.")
    try:
        row = conn.execute("SELECT id,protocol,base_url,ciphertext FROM api_keys WHERE token=?", (token,)).fetchone()
    except sqlite3.Error as exc:
        raise KeyStoreError("Could not read the stored API key.") from exc
    if row is None or row[1] != connection.protocol or row[2] != connection.base_url:
        raise KeyStoreError("API key token does not match this provider connection.")
    try:
        return _unprotect(row[3], _entropy(row[0], row[1], row[2])).decode("utf-8")
    except (UnicodeError, ValueError) as exc:
        raise KeyStoreError("Stored API key is invalid or corrupted.") from exc


def delete(conn: sqlite3.Connection, profile_id: str) -> None:
    try:
        conn.execute("DELETE FROM api_keys WHERE id=?", (profile_id,))
    except sqlite3.Error as exc:
        raise KeyStoreError("Could not delete the stored API key.") from exc


def prune(conn: sqlite3.Connection, profiles: list) -> None:
    valid = {profile.id: (profile.protocol, profile.base_url) for profile in profiles}
    try:
        rows = conn.execute("SELECT id,protocol,base_url FROM api_keys").fetchall()
        conn.executemany("DELETE FROM api_keys WHERE id=?", [
            (row[0],) for row in rows if valid.get(row[0]) != (row[1], row[2])
        ])
    except (sqlite3.Error, AttributeError) as exc:
        raise KeyStoreError("Could not prune stored API keys.") from exc
