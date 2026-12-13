"""Contains misc utilities for the rest of stationd.

Currently:
- pydantic models for the config toml file.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_snake


class StationdModel(BaseModel):
    """The base stationd model with common model config settings.

    model_config doesn't apply recursively so it can't be put in Config,
    instead each of our models inherits from this to get the shared settings.
    """

    model_config = ConfigDict(
        # Allow the toml settings to have dashes in them
        alias_generator=lambda x: to_snake(x).replace("_", "-"),
        # Only allow the settings we specify are valid, error on others.
        extra='forbid',
    )


class GPIOModel(StationdModel):
    """Config for each GPIO pin.

    Used to construct LineOut.
    """

    chip: int
    line: int
    default: Literal['on', 'off'] = 'off'


class DeviceModel(StationdModel):
    """Base for every device but not useful on its own.

    Every device has a name at least, but this doesn't specify any extra
    behavior.
    """

    name: str


class AccessoryModel(DeviceModel):
    """Used to configure Accessory and Relay classes.

    These devices only have a singe on/off switch. Relays technically should
    select between two behaviors so `power` isn't quite right but I don't feel
    like modeling that right now.
    """

    power: GPIOModel


class TxAmplifierModel(DeviceModel):
    """Used to configure TxAmplifier."""

    pa_power: GPIOModel
    rf_ptt: GPIOModel


class RxTxAmplifierModel(TxAmplifierModel):
    """Used to configure RxTxAmplifier."""

    tr_relay: GPIOModel
    lna: GPIOModel
    polarization: GPIOModel


class Config(StationdModel):
    """Top level config.

    In addition to the devices, `addr` and `port` configure the listening
    socket and `temp_sensor` is the path to the onboard temperature sensor.
    That could probably be a device somehow but it's not modeled yet.
    """

    addr: str
    port: int
    temp_sensor: Path
    rxtx_amplifier: list[RxTxAmplifierModel]
    tx_amplifier: list[TxAmplifierModel]
    accessory: list[AccessoryModel]
    guarded_relay: list[AccessoryModel]
