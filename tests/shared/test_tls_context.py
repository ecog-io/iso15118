import datetime

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from iso15118.shared.security import CertPath, get_ssl_context, pki_file
from iso15118.shared.settings import SettingKey, shared_settings


@pytest.fixture
def pki(tmp_path, monkeypatch):
    """A PKI folder with only a V2G root, enough for a TLS 1.2 client context."""
    monkeypatch.setitem(shared_settings, SettingKey.PKI_PATH, f"{tmp_path}/")
    monkeypatch.setitem(shared_settings, SettingKey.ENABLE_TLS_1_3, False)
    monkeypatch.setitem(shared_settings, SettingKey.TLS_KEYLOG, None)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "V2GRootCA")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    (tmp_path / "iso15118_2" / "certs").mkdir(parents=True)
    with open(CertPath.V2G_ROOT_PEM, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return tmp_path


def test_the_key_log_is_off_unless_asked_for(pki):
    assert get_ssl_context(False).keylog_filename is None
    shared_settings[SettingKey.TLS_KEYLOG] = str(pki / "keys.log")
    assert get_ssl_context(False).keylog_filename == str(pki / "keys.log")


def test_iso20_needs_tls_1_3_to_change_anything(pki):
    # Without ENABLE_TLS_1_3 a -20 request still reads the -2 folder; there is no
    # iso15118_20 folder here, so reading it would raise.
    assert get_ssl_context(False, iso20=True) is not None


def test_iso20_reads_the_iso20_pki_folder_else_the_iso2_one(tmp_path, monkeypatch):
    monkeypatch.setitem(shared_settings, SettingKey.PKI_PATH, f"{tmp_path}/")
    path = f"{tmp_path}/iso15118_2/certs/seccLeafCert.der"
    assert pki_file(path, False) == path
    assert pki_file(path, True) == path  # no iso15118_20 folder: the -2 file
    (tmp_path / "iso15118_20").mkdir()
    assert pki_file(path, True) == f"{tmp_path}/iso15118_20/certs/seccLeafCert.der"
