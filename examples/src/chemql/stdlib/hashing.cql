// hashing — Checksums, message digests, HMAC, and random identifiers. (ChemQL standard library)

[[[
def _h_text(value, name="text"):
    if not isinstance(value, str):
        raise ValueError(name + " must be text.")
    return value

def _h_md5(text):
    """MD5 hex digest (not for security)."""
    import hashlib
    return hashlib.md5(_h_text(text).encode("utf-8")).hexdigest()

def _h_sha1(text):
    """SHA-1 hex digest (not for security)."""
    import hashlib
    return hashlib.sha1(_h_text(text).encode("utf-8")).hexdigest()

def _h_sha256(text):
    """SHA-256 hex digest."""
    import hashlib
    return hashlib.sha256(_h_text(text).encode("utf-8")).hexdigest()

def _h_sha512(text):
    """SHA-512 hex digest."""
    import hashlib
    return hashlib.sha512(_h_text(text).encode("utf-8")).hexdigest()

def _h_blake2b(text):
    """BLAKE2b hex digest."""
    import hashlib
    return hashlib.blake2b(_h_text(text).encode("utf-8")).hexdigest()

def _h_hmac_sha256(key, text):
    """HMAC-SHA256 hex digest of text using a secret key."""
    import hashlib
    import hmac
    return hmac.new(_h_text(key, "key").encode("utf-8"), _h_text(text).encode("utf-8"), hashlib.sha256).hexdigest()

def _h_crc32(text):
    """CRC-32 checksum as an integer."""
    import zlib
    return zlib.crc32(_h_text(text).encode("utf-8")) & 0xFFFFFFFF

def _h_file_sha256(path):
    """SHA-256 hex digest of a file's contents."""
    import hashlib
    digest = hashlib.sha256()
    with open(_h_text(path, "path"), "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def _h_uuid4():
    """A random UUID."""
    import uuid
    return str(uuid.uuid4())

def _h_token_hex(nbytes=16):
    """Cryptographically secure random hex text of `nbytes` bytes."""
    import secrets
    if int(nbytes) < 1 or int(nbytes) > 1024:
        raise ValueError("nbytes must be between 1 and 1024.")
    return secrets.token_hex(int(nbytes))
]]]

public func md5{text}
    return _h_md5(text)
endfunc

public func sha1{text}
    return _h_sha1(text)
endfunc

public func sha256{text}
    return _h_sha256(text)
endfunc

public func sha512{text}
    return _h_sha512(text)
endfunc

public func blake2b{text}
    return _h_blake2b(text)
endfunc

public func hmac_sha256{key, text}
    return _h_hmac_sha256(key, text)
endfunc

public func crc32{text}
    return _h_crc32(text)
endfunc

public func file_sha256{path}
    return _h_file_sha256(path)
endfunc

public func uuid4{}
    return _h_uuid4()
endfunc

public func token_hex{nbytes=16}
    return _h_token_hex(nbytes)
endfunc
