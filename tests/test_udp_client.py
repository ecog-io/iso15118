import socket

from iso15118.evcc.transport import udp_client
from iso15118.evcc.transport.udp_client import UDPClient
from iso15118.shared.exceptions import NoLinkLocalAddressError


def test_no_link_local_address_yet_gives_an_unbound_socket(monkeypatch):
    def no_address(nic: str):
        raise NoLinkLocalAddressError(nic)

    monkeypatch.setattr(udp_client, "_get_link_local_addr", no_address)
    iface = socket.if_nameindex()[0][1]
    sock = UDPClient._create_socket(iface)  # used to raise: the EVCC handler died
    try:
        assert sock.getsockname()[1] == 0  # not bound: binds on the first sendto()
    finally:
        sock.close()
