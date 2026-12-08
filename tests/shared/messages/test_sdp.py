from unittest.mock import AsyncMock, Mock

import pytest

from iso15118.evcc.comm_session_handler import CommunicationSessionHandler
from iso15118.shared.exceptions import InvalidSDPResponseError
from iso15118.shared.messages.enums import ISOV2PayloadTypes, Protocol
from iso15118.shared.messages.sdp import SDPResponse, Security, Transport
from iso15118.shared.messages.v2gtp import V2GTPMessage
from iso15118.shared.notifications import UDPPacketNotification

SECC_IP = bytes.fromhex("fe8000000000000018d793fffeb0b607")


def sdp_response_payload(port: int) -> bytes:
    return (
        SECC_IP
        + port.to_bytes(2, "big")
        + Security.NO_TLS.to_bytes(1, "big")
        + Transport.TCP.to_bytes(1, "big")
    )


def test_accepts_a_port_in_the_dynamic_range():
    response = SDPResponse.from_payload(sdp_response_payload(52324))
    assert response.port == 52324
    assert "52324" in repr(response)


@pytest.mark.parametrize("port", [41711, 49151])
def test_rejects_a_port_below_the_dynamic_range(port):
    with pytest.raises(InvalidSDPResponseError):
        SDPResponse.from_payload(sdp_response_payload(port))


@pytest.mark.asyncio
async def test_an_out_of_range_port_starts_a_new_sdp_cycle():
    # Seen on a real SECC: port 41711 left a half-built response whose
    # __repr__ crashed the handler, so no further SDP request was sent.
    handler = Mock(spec=CommunicationSessionHandler)
    handler.restart_sdp = AsyncMock()
    packet = V2GTPMessage(
        Protocol.UNKNOWN,
        ISOV2PayloadTypes.SDP_RESPONSE,
        sdp_response_payload(41711),
    ).to_bytes()

    await CommunicationSessionHandler.process_incoming_udp_packet(
        handler, UDPPacketNotification(packet, ("fe80::1", 15118))
    )

    handler.restart_sdp.assert_awaited_once_with(True)
