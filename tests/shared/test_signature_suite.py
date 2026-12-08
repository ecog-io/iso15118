"""XML signatures by key curve: -2 keys (P-256) sign as before, -20 keys
(P-521) sign with SHA-512 and a 132-byte r || s ([V2G20-2473]/[V2G20-2475]).

The EXI codec is a stand-in that returns the JSON bytes, so no Java is
needed: what is checked is the digest, the method URIs and the ECDSA math.
"""

import datetime
import hashlib

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from iso15118.shared.exi_codec import EXI
from iso15118.shared.iexi_codec import IEXICodec
from iso15118.shared.security import create_signature, verify_signature
from iso15118.shared.settings import SettingKey, shared_settings


class JsonCodec(IEXICodec):
    """Deterministic bytes in place of EXI."""

    def encode(self, message: str, namespace: str) -> bytes:
        return message.encode()

    def decode(self, stream: bytes, namespace: str) -> str:
        return stream.decode()

    def get_version(self) -> str:
        return "json"


@pytest.fixture(autouse=True)
def codec(monkeypatch):
    monkeypatch.setitem(shared_settings, SettingKey.MESSAGE_LOG_JSON, False)
    monkeypatch.setitem(shared_settings, SettingKey.MESSAGE_LOG_EXI, False)
    exi = EXI()
    old = exi.exi_codec
    exi.set_exi_codec(JsonCodec())
    yield
    exi.exi_codec = old


def cert_der(key) -> bytes:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "leaf")])
    now = datetime.datetime.now(datetime.timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA512())
        .public_bytes(serialization.Encoding.DER)
    )


ELEMENT = [("id1", b"the EXI of the signed element")]


@pytest.mark.parametrize(
    ("curve", "algo", "length", "digest"),
    [
        (ec.SECP521R1(), "sha512", 132, hashlib.sha512),
        (ec.SECP256R1(), "sha256", 64, hashlib.sha256),
    ],
)
def test_the_curve_picks_hash_uris_and_value_length(curve, algo, length, digest):
    key = ec.generate_private_key(curve)
    signature = create_signature(ELEMENT, key)
    info = signature.signed_info
    assert info.signature_method.algorithm.endswith(f"#ecdsa-{algo}")
    assert info.reference[0].digest_method.algorithm.endswith(f"#{algo}")
    assert info.reference[0].digest_value == digest(ELEMENT[0][1]).digest()
    assert len(signature.signature_value.value) == length
    assert verify_signature(signature, ELEMENT, cert_der(key))


def test_a_changed_element_fails():
    key = ec.generate_private_key(ec.SECP521R1())
    signature = create_signature(ELEMENT, key)
    assert not verify_signature(signature, [("id1", b"other")], cert_der(key))


def test_another_key_fails():
    signature = create_signature(ELEMENT, ec.generate_private_key(ec.SECP521R1()))
    other = cert_der(ec.generate_private_key(ec.SECP521R1()))
    assert not verify_signature(signature, ELEMENT, other)


def test_a_p256_sized_value_for_a_p521_key_fails():
    key = ec.generate_private_key(ec.SECP521R1())
    signature = create_signature(ELEMENT, key)
    signature.signature_value.value = signature.signature_value.value[:64]
    assert not verify_signature(signature, ELEMENT, cert_der(key))
