import logging
from unittest.mock import AsyncMock, Mock, patch

import pytest

from iso15118.evcc import EVCCConfig
from iso15118.evcc.controller.simulator import PRECHARGE_TIME_LIMIT, SimEVController
from iso15118.secc.controller.simulator import SimEVSEController
from iso15118.shared.messages.datatypes import PVEVSEPresentVoltage
from iso15118.shared.messages.enums import Protocol, UnitSymbol
from iso15118.shared.messages.iso15118_20.common_types import RationalNumber

EV_VOLTAGE = 450


def volts(value: int) -> RationalNumber:
    return RationalNumber(exponent=0, value=value)


@pytest.fixture
def clock():
    with patch("iso15118.evcc.controller.simulator.time") as time_mock:
        time_mock.monotonic = Mock(return_value=100.0)
        yield time_mock.monotonic


@pytest.fixture
def ev(clock):
    ev = SimEVController(EVCCConfig())
    present_voltage = AsyncMock(return_value=volts(EV_VOLTAGE))
    with patch.object(ev, "get_present_voltage", present_voltage):
        yield ev


@pytest.mark.asyncio
async def test_far_from_ev_voltage_is_not_precharged(ev, clock):
    # Many fast cycles must not count as done while the EVSE is still ramping.
    for _ in range(100):
        assert not await ev.is_precharged(volts(84))


@pytest.mark.asyncio
async def test_within_tolerance_is_precharged(ev):
    assert not await ev.is_precharged(volts(EV_VOLTAGE - 20))
    assert await ev.is_precharged(volts(EV_VOLTAGE - 19))
    assert await ev.is_precharged(volts(EV_VOLTAGE + 19))


@pytest.mark.asyncio
async def test_exact_match_is_precharged(ev):
    assert await ev.is_precharged(volts(EV_VOLTAGE))


@pytest.mark.asyncio
async def test_physical_value_is_precharged(ev):
    evse_voltage = PVEVSEPresentVoltage(
        multiplier=0, value=EV_VOLTAGE - 5, unit=UnitSymbol.VOLTAGE
    )
    assert await ev.is_precharged(evse_voltage)


@pytest.mark.asyncio
async def test_time_limit_gives_up_with_warning(ev, clock, caplog):
    # Responses keep coming in, so this is all one precharge.
    for _ in range(int(PRECHARGE_TIME_LIMIT / 0.5)):
        assert not await ev.is_precharged(volts(84))
        clock.return_value += 0.5
    with caplog.at_level(logging.WARNING):
        assert await ev.is_precharged(volts(84))
    assert "Precharge not complete" in caplog.text
    # The answer stays True for the rest of this precharge (-20 asks twice).
    assert await ev.is_precharged(volts(84))


@pytest.mark.asyncio
async def test_next_precharge_starts_a_new_clock(ev, clock):
    for _ in range(int(PRECHARGE_TIME_LIMIT / 0.5)):
        await ev.is_precharged(volts(84))
        clock.return_value += 0.5
    assert await ev.is_precharged(volts(84))
    # The next session precharges much later; its clock starts afresh.
    clock.return_value += 600
    assert not await ev.is_precharged(volts(84))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "protocol",
    [Protocol.DIN_SPEC_70121, Protocol.ISO_15118_2, Protocol.ISO_15118_20_DC],
)
async def test_stock_pair_precharges_within_tolerance(protocol, caplog):
    # The stock simulators as the PreCharge states drive them: the SECC gets
    # the EV target voltage, the EV checks the EVSE present voltage it reports.
    ev = SimEVController(EVCCConfig())
    evse = SimEVSEController()
    if protocol == Protocol.ISO_15118_20_DC:
        target = (await ev.get_target_voltage()).get_decimal_value()
    else:
        params = await ev.get_dc_charge_params()
        target = params.dc_target_voltage.get_decimal_value()
    await evse.send_charging_command(target, 0, is_precharge=True)
    with caplog.at_level(logging.WARNING):
        assert await ev.is_precharged(await evse.get_evse_present_voltage(protocol))
    assert "Precharge not complete" not in caplog.text
