"""-20 EVCC Plug & Charge: the -20 PKI tree, SHA-512 signatures, and the
MeteringConfirmationReq the SECC asks for in the DC charge loop.

The EXI codec is a JSON stand-in (no Java needed).
"""

import datetime
import time
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from iso15118.evcc.states.iso15118_20_states import (
    AuthorizationSetup,
    DCChargeLoop,
    MeteringConfirmation,
    SessionStop,
    Terminate,
)
from iso15118.shared.exi_codec import EXI
from iso15118.shared.messages.enums import (
    AuthEnum,
    ControlMode,
    ISOV20PayloadTypes,
    Namespace,
    Protocol,
    ServiceV20,
)
from iso15118.shared.messages.iso15118_20.common_messages import (
    AuthorizationReq,
    AuthorizationSetupRes,
    EIMAuthReqParams,
    MeteringConfirmationReq,
    MeteringConfirmationRes,
    PnCAuthSetupResParams,
    SelectedEnergyService,
    SessionStopRes,
)
from iso15118.shared.messages.iso15118_20.common_types import (
    EVSENotification,
    EVSEStatus,
    MessageHeader,
    MeterInfo,
    RationalNumber,
    ResponseCode,
)
from iso15118.shared.messages.iso15118_20.dc import (
    DCChargeLoopReq,
    DCChargeLoopRes,
    DynamicDCChargeLoopRes,
)
from iso15118.shared.security import verify_signature
from iso15118.shared.settings import SettingKey, shared_settings
from tests.shared.test_signature_suite import JsonCodec

PASSWORD = b"12345"
SESSION_ID = "0102030405060708"


def _cert(subject, key, issuer=None, issuer_key=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .issuer_name(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer or subject)])
        )
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(issuer_key or key, hashes.SHA512())
        .public_bytes(serialization.Encoding.DER)
    )


@pytest.fixture
def pki(tmp_path, monkeypatch):
    """A -20 contract chain (P-521) in <PKI_PATH>/iso15118_20, none in iso15118_2."""
    monkeypatch.setitem(shared_settings, SettingKey.PKI_PATH, f"{tmp_path}/")
    monkeypatch.setitem(shared_settings, SettingKey.MESSAGE_LOG_JSON, False)
    monkeypatch.setitem(shared_settings, SettingKey.MESSAGE_LOG_EXI, False)
    certs = tmp_path / "iso15118_20" / "certs"
    keys = tmp_path / "iso15118_20" / "private_keys"
    certs.mkdir(parents=True)
    keys.mkdir()
    sub1, sub2, leaf = (ec.generate_private_key(ec.SECP521R1()) for _ in range(3))
    files = {
        "moSubCA1Cert.der": _cert("MOSubCA1", sub1),
        "moSubCA2Cert.der": _cert("MOSubCA2", sub2, "MOSubCA1", sub1),
        "contractLeafCert.der": _cert("EMAID1", leaf, "MOSubCA2", sub2),
    }
    for name, data in files.items():
        (certs / name).write_bytes(data)
    (keys / "contractLeaf.key").write_bytes(
        leaf.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.BestAvailableEncryption(PASSWORD),
        )
    )
    (keys / "contractLeafPassword.txt").write_bytes(PASSWORD)
    exi = EXI()
    old = exi.exi_codec
    exi.set_exi_codec(JsonCodec())
    yield files
    exi.exi_codec = old


@pytest.fixture
def session(comm_evcc_session_mock):
    comm_evcc_session_mock.protocol = Protocol.ISO_15118_20_DC
    comm_evcc_session_mock.session_id = SESSION_ID
    comm_evcc_session_mock.control_mode = ControlMode.DYNAMIC
    comm_evcc_session_mock.selected_schedule_tuple_id = None
    comm_evcc_session_mock.selected_energy_service = SelectedEnergyService(
        service=ServiceV20.DC, is_free=True, parameter_set=None
    )
    comm_evcc_session_mock.authorization_req_message = None
    comm_evcc_session_mock.config = Mock(confirm_metering=True)
    controller = comm_evcc_session_mock.ev_controller
    controller.continue_charging = AsyncMock(return_value=True)
    controller.is_cert_install_needed = AsyncMock(return_value=False)
    return comm_evcc_session_mock


def _header():
    return MessageHeader(session_id=SESSION_ID, timestamp=time.time())


def _setup_res(services):
    return AuthorizationSetupRes(
        header=_header(),
        response_code=ResponseCode.OK,
        auth_services=services,
        cert_install_service=False,
        pnc_as_res=PnCAuthSetupResParams(gen_challenge=bytes(range(16))),
    )


def _signed(message, element, files):
    exi = EXI().to_exi(element, Namespace.ISO_V20_COMMON_MSG)
    return verify_signature(
        message.header.signature, [("id1", exi)], files["contractLeafCert.der"]
    )


@pytest.mark.asyncio
async def test_pnc_authorization_uses_the_iso20_tree_and_sha512(pki, session):
    state = AuthorizationSetup(session)
    await state.process_message(_setup_res([AuthEnum.PNC, AuthEnum.EIM]))
    auth_req = cast(AuthorizationReq, state.message)
    assert auth_req.selected_auth_service == AuthEnum.PNC
    chain = auth_req.pnc_params.contract_cert_chain
    assert chain.certificate == pki["contractLeafCert.der"]
    assert chain.sub_certificates.certificates == [
        pki["moSubCA2Cert.der"],
        pki["moSubCA1Cert.der"],
    ]
    assert auth_req.pnc_params.gen_challenge == bytes(range(16))
    method = auth_req.header.signature.signed_info.signature_method.algorithm
    assert method.endswith("#ecdsa-sha512")
    assert _signed(auth_req, auth_req.pnc_params, pki)


@pytest.mark.asyncio
async def test_no_iso20_contract_files_falls_back_to_eim(pki, session, tmp_path):
    (tmp_path / "iso15118_20" / "certs" / "contractLeafCert.der").unlink()
    state = AuthorizationSetup(session)
    await state.process_message(_setup_res([AuthEnum.PNC, AuthEnum.EIM]))
    auth_req = cast(AuthorizationReq, state.message)
    assert auth_req.selected_auth_service == AuthEnum.EIM
    assert auth_req.pnc_params is None
    assert auth_req.header.signature is None


def _loop_res(notification=None, meter=True):
    return DCChargeLoopRes(
        header=_header(),
        response_code=ResponseCode.OK,
        evse_status=(
            EVSEStatus(notification_max_delay=10, evse_notification=notification)
            if notification
            else None
        ),
        meter_info=(
            MeterInfo(meter_id="M1", charged_energy_reading_wh=1234) if meter else None
        ),
        evse_present_current=RationalNumber(exponent=0, value=10),
        evse_present_voltage=RationalNumber(exponent=0, value=400),
        evse_power_limit_achieved=False,
        evse_current_limit_achieved=False,
        evse_voltage_limit_achieved=False,
        dynamic_dc_charge_loop_res=DynamicDCChargeLoopRes(
            evse_maximum_charge_power=RationalNumber(exponent=3, value=11),
            evse_minimum_charge_power=RationalNumber(exponent=0, value=0),
            evse_maximum_charge_current=RationalNumber(exponent=0, value=21),
            evse_maximum_voltage=RationalNumber(exponent=0, value=900),
        ),
    )


async def _authorized(session, pnc: bool):
    state = AuthorizationSetup(session)
    services = [AuthEnum.PNC, AuthEnum.EIM] if pnc else [AuthEnum.EIM]
    await state.process_message(_setup_res(services))
    session.authorization_req_message = state.message


@pytest.mark.asyncio
async def test_the_secc_asks_for_metering_confirmation(pki, session):
    await _authorized(session, pnc=True)
    state = DCChargeLoop(session)
    await state.process_message(_loop_res(EVSENotification.METERING_CONFIRMATION))
    request = state.message
    assert isinstance(request, MeteringConfirmationReq)
    assert state.next_state is MeteringConfirmation
    assert state.next_v2gtp_msg.payload_type == ISOV20PayloadTypes.METERING_CONFIRMATION
    data = request.signed_metering_data
    assert data.session_id == SESSION_ID and data.meter_info.meter_id == "M1"
    assert data.dynamic_smart_meter_data is not None
    assert _signed(request, data, pki)


@pytest.mark.asyncio
@pytest.mark.parametrize(("pnc", "meter"), [(False, True), (True, False)])
async def test_no_pnc_or_no_meter_info_the_loop_goes_on(pki, session, pnc, meter):
    await _authorized(session, pnc=pnc)
    state = DCChargeLoop(session)
    await state.process_message(
        _loop_res(EVSENotification.METERING_CONFIRMATION, meter=meter)
    )
    assert isinstance(state.message, DCChargeLoopReq)


@pytest.mark.asyncio
async def test_confirm_metering_off_the_loop_goes_on_unsigned(pki, session):
    session.config.confirm_metering = False
    await _authorized(session, pnc=True)
    state = DCChargeLoop(session)
    await state.process_message(_loop_res(EVSENotification.METERING_CONFIRMATION))
    assert isinstance(state.message, DCChargeLoopReq)


@pytest.mark.asyncio
async def test_metering_confirmation_res_resumes_the_charge_loop(pki, session):
    session.authorization_req_message = AuthorizationReq(
        header=_header(),
        selected_auth_service=AuthEnum.EIM,
        eim_params=EIMAuthReqParams(),
    )
    state = MeteringConfirmation(session)
    await state.process_message(
        MeteringConfirmationRes(header=_header(), response_code=ResponseCode.OK)
    )
    assert isinstance(state.message, DCChargeLoopReq)
    assert state.next_state is DCChargeLoop


class NoMeteringCodec(JsonCodec):
    """A codec without the SignedMeteringData grammar: no bytes, like rexi 1.0.3."""

    def encode(self, message: str, namespace: str) -> bytes:
        return b"" if '"SignedMeteringData"' in message[:40] else message.encode()


@pytest.mark.asyncio
async def test_a_codec_without_metering_confirmation_keeps_the_loop_going(pki, session):
    await _authorized(session, pnc=True)
    EXI().set_exi_codec(NoMeteringCodec())
    state = DCChargeLoop(session)
    await state.process_message(_loop_res(EVSENotification.METERING_CONFIRMATION))
    assert isinstance(state.message, DCChargeLoopReq)


@pytest.mark.asyncio
async def test_session_stop_before_power_delivery_terminates(session):
    """The EV stopped before PowerDelivery (its control mode was not offered)."""
    session.charging_session_stop_v20 = None
    session.service_renegotiation_supported = False
    session.writer = Mock()
    state = SessionStop(session)
    await state.process_message(
        SessionStopRes(header=_header(), response_code=ResponseCode.OK)
    )
    assert state.next_state is Terminate
    assert session.stop_reason.reason == "Communication session terminated"
