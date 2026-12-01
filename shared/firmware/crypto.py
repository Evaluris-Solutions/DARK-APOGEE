"""
Shared satellite firmware crypto — DARK APOGEE.

This exact module is baked, byte-for-byte, into all three spacecraft images
(sat-alpha, sat-bravo, sat-charlie). That is the whole point of Act II: the fleet
ships one firmware build, so one passphrase derives one AES key used across every
satellite. Recover it from the weakest node (alpha, which leaks it in plaintext via
MEMORY_DUMP) and you can read and command bravo and charlie too.

Vulnerabilities demonstrated:
  1. Fleet-wide key reuse — identical passphrase → identical derived key on every satellite
  2. Hardcoded passphrase stored in firmware memory, readable via MEMORY_DUMP at 0x2000
  3. Fixed, non-secret salt + null IV → deterministic, replayable encryption
  4. Known-plaintext attack trivially recovers the keystream (CCSDS header is fixed)

Real-world parallel: Turla APT's static satellite-uplink keys (2015).
"""
from Crypto.Protocol.KDF import PBKDF2
from Crypto.Hash import SHA256
from Crypto.Cipher import AES

# ── Fleet-wide key derivation parameters ─────────────────────────
# SALT is fixed and identical across the fleet. It is NOT secret by itself —
# the secret is the passphrase, and the whole lesson is that the passphrase is
# both reused fleet-wide AND recoverable from firmware memory on alpha.
SALT       = b"DARKAPOGEE-SALT"
ITERATIONS = 100_000
NULL_IV    = b"\x00" * 16


def derive_key(passphrase: str) -> bytes:
    """PBKDF2-HMAC-SHA256 → 16-byte AES-128 key. Identical on all three satellites
    because the passphrase (SAT_KEY_PASSPHRASE) is identical on all three."""
    if isinstance(passphrase, bytes):
        passphrase = passphrase.decode()
    return PBKDF2(passphrase, SALT, dkLen=16, count=ITERATIONS, hmac_hash_module=SHA256)


# ══════════════════════════════════════════════════════════════════
#  AES-128-CBC with null IV  (bravo / charlie encrypted TM + TC)
# ══════════════════════════════════════════════════════════════════
def encrypt_payload(key: bytes, data: bytes) -> bytes:
    """AES-128-CBC, null IV, PKCS7 pad. Same construction as ORBITAL-EXPLOIT's
    encrypt_packet, but keyed via derive_key() instead of a literal constant."""
    pad    = 16 - (len(data) % 16)
    padded = data + bytes([pad] * pad)
    cipher = AES.new(key, AES.MODE_CBC, iv=NULL_IV)
    return cipher.encrypt(padded)


def decrypt_payload(key: bytes, data: bytes) -> bytes:
    """Reverse of encrypt_payload. Returns b'' on a malformed/short ciphertext."""
    if not data or len(data) % 16 != 0:
        return b""
    cipher = AES.new(key, AES.MODE_CBC, iv=NULL_IV)
    plain  = cipher.decrypt(data)
    pad    = plain[-1] if plain else 0
    return plain[:-pad] if 1 <= pad <= 16 else plain


# ══════════════════════════════════════════════════════════════════
#  Simulated firmware memory
#  Attacker triggers MEMORY_DUMP → reads back the passphrase bytes.
#  Different address (0x2000) and a human passphrase, vs ORBITAL-EXPLOIT's
#  flat key at 0x1000.
# ══════════════════════════════════════════════════════════════════
def build_memory(sat_name: str, passphrase: str) -> bytearray:
    """Return a 0x3000-byte firmware image with the key passphrase at 0x2000."""
    if isinstance(passphrase, str):
        passphrase = passphrase.encode()
    mem = bytearray(0x3000)
    sid = f"SAT-{sat_name.upper()}".encode()[:16]
    mem[0x0000:0x0000 + len(sid)]   = sid
    fwv = b"fw-r1-2024-RELEASE\x00"
    mem[0x0100:0x0100 + len(fwv)]   = fwv
    # ── Key passphrase HERE (0x2000) — recoverable on alpha (plaintext TM) ──
    mem[0x2000:0x2000 + len(passphrase)] = passphrase
    mem[0x2100:0x2108]              = b"\xDE\xAD\xBE\xEF\xCA\xFE\xBA\xBE"  # magic
    return mem


def memory_dump(mem: bytearray, address: int, length: int) -> bytes:
    """Dump firmware memory — VULNERABILITY: leaks the key passphrase at 0x2000."""
    if address < 0 or address >= len(mem):
        return b""
    end = min(address + length, len(mem))
    return bytes(mem[address:end])
