import pytest
from pydantic.v1 import ValidationError

from iso15118.evcc.control_mode import pick_control_mode
from iso15118.evcc.controller.simulator import SimEVController
from iso15118.evcc.evcc_config import EVCCConfig
from iso15118.shared.messages.enums import ControlMode, ParameterName, ServiceV20
from iso15118.shared.messages.iso15118_20.common_messages import (
    MatchedService,
    Parameter,
    ParameterSet,
)

SCHEDULED, DYNAMIC = ControlMode.SCHEDULED, ControlMode.DYNAMIC


def _set(set_id, *modes):
    return ParameterSet(
        id=set_id,
        parameters=[
            Parameter(name=ParameterName.CONTROL_MODE, int_value=int(m)) for m in modes
        ],
    )


@pytest.mark.parametrize(
    "offered, wanted, picked",
    [
        ([SCHEDULED, DYNAMIC], None, DYNAMIC),  # unset: Dynamic when offered
        ([DYNAMIC, SCHEDULED], None, DYNAMIC),
        ([SCHEDULED], None, SCHEDULED),
        ([SCHEDULED, DYNAMIC], SCHEDULED, SCHEDULED),  # the knob forces it
        ([DYNAMIC], SCHEDULED, None),  # not offered: no silent fallback
        ([], DYNAMIC, None),
    ],
)
def test_pick_control_mode(offered, wanted, picked):
    assert pick_control_mode(offered, wanted) == picked


def test_config_reads_control_mode_by_name():
    assert EVCCConfig().control_mode is None
    assert EVCCConfig(controlMode="Scheduled").control_mode == SCHEDULED
    assert EVCCConfig(controlMode="dynamic").control_mode == DYNAMIC
    assert EVCCConfig(controlMode=None).control_mode is None
    with pytest.raises(ValidationError):
        EVCCConfig(controlMode="Bidirectional")


@pytest.mark.asyncio
@pytest.mark.parametrize("wanted, set_id", [(None, 1), ("Scheduled", 2)])
async def test_ev_selects_the_parameter_set_offering_the_mode(wanted, set_id):
    # The SECC offers each mode as its own parameter set, Dynamic first.
    service = MatchedService(
        service=ServiceV20.DC,
        is_energy_service=True,
        is_free=True,
        parameter_sets=[_set(1, DYNAMIC), _set(2, SCHEDULED)],
    )
    ev = SimEVController(EVCCConfig(controlMode=wanted))
    selected = await ev.select_energy_service_v20([service])
    assert selected.parameter_set.id == set_id


def test_force_takes_the_wanted_mode_even_when_not_offered():
    assert pick_control_mode([DYNAMIC], SCHEDULED, force=True) == SCHEDULED
    assert pick_control_mode([], SCHEDULED, force=True) == SCHEDULED
    assert pick_control_mode([DYNAMIC, SCHEDULED], None, force=True) == DYNAMIC
    assert EVCCConfig().force_control_mode is False
    assert EVCCConfig(forceControlMode=True).force_control_mode is True
