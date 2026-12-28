import base64
import hashlib
import json
import os
from pathlib import Path
import time
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field

from .verify import StrictModel


class Envelope(StrictModel):
    version: int
    sender: str
    recipient: str
    run_id: str
    input_hash: str
    action: str
    payload: dict
    nonce: str = Field(min_length=1, max_length=64)
    expiry: int


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def create_secret_file(path: Path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    # POSIX permissions apply at creation, so no other reader sees a wider mode first.
    return os.fdopen(os.open(path, flags, 0o600), "wb")


def load_private(directory: Path, agent_id: str):
    path = directory / f"{agent_id}.key"
    directory.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        key = Ed25519PrivateKey.generate()
        with create_secret_file(path) as file:
            file.write(key.private_bytes_raw())
    return Ed25519PrivateKey.from_private_bytes(path.read_bytes())


def sign(key, sender, run, action, payload, *, nonce=None, expiry=None):
    envelope = Envelope(
        version=1, sender=sender, recipient="kitproof", run_id=run["id"],
        input_hash=run["input_hash"], action=action, payload=payload,
        nonce=nonce or uuid4().hex, expiry=expiry if expiry is not None else int(time.time()) + 90,
    ).model_dump()
    return envelope, base64.b64encode(key.sign(canonical(envelope))).decode("ascii")


def authentic_signer(profiles, envelope, signature):
    try:
        message = canonical(envelope)
        signed = base64.b64decode(signature, validate=True)
    except (TypeError, ValueError):
        return None
    # Verify the claimed key first. A second registered match is evidence against its owner.
    sorted_profiles = sorted(profiles, key=lambda row: row["id"] != envelope["sender"])
    for row in sorted_profiles:
        try:
            Ed25519PublicKey.from_public_bytes(row["public_key"]).verify(signed, message)
            return row["id"]
        except InvalidSignature:
            continue
    return None
