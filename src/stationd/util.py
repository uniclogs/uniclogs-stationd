"""Contains misc utilities for the rest of stationd.

Currently:
- pydantic models for the config toml file.
"""

from ipaddress import IPv4Address
from pathlib import Path
from threading import Lock
from typing import Literal

import gpiod
from pydantic import BaseModel, ConfigDict, NonNegativeInt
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

    chip: NonNegativeInt
    line: NonNegativeInt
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

    addr: IPv4Address
    port: NonNegativeInt
    temp_sensor: Path
    rxtx_amplifier: list[RxTxAmplifierModel] = []
    tx_amplifier: list[TxAmplifierModel] = []
    accessory: list[AccessoryModel] = []
    guarded_relay: list[AccessoryModel] = []


class MaxPTTError(Exception):
    """Exception raised when maximum PTT connections are exceeded.

    Prevents exceeding the configured maximum number of simultaneous PTT
    connections.
    """


class PTTConflictError(Exception):
    """Exception raised when PTT operation conflicts with current state.

    The requested PTT operation cannot be performed due to conflicting hardware
    states.
    """


class ActivePTT:
    """Thread safe counter for tracking simultaneous PTT activations.

    At most PTT_MAX_COUNT PTT lines can be active at one time and this information needs to be
    shared across all accessories and amplifiers.
    """

    PTT_MAX_COUNT = 1

    def __init__(self) -> None:
        """Create a PTT counter initialized to 0."""
        self.count = 0
        self._lock = Lock()

    def inc(self) -> None:
        with self._lock:
            if self.count >= self.PTT_MAX_COUNT:
                raise MaxPTTError
            self.count += 1

    def dec(self) -> None:
        with self._lock:
            self.count = max(self.count - 1, 0)


class NoChangeError(Exception):
    """Exception raised when a component is commanded to its current state.

    Not really an error but it does make control flow easier
    """


class LineOut:
    """GPIO output line controller using gpiod.

    A simple interface for controlling GPIO output lines using the libgpiod library. It wraps
    the gpiod functionality to provide easy setting and getting of GPIO line values.
    """

    def __init__(self, config: GPIOModel) -> None:
        """Initialize a GPIO output line."""
        self._line = gpiod.request_lines(
            f"/dev/gpiochip{config.chip}",
            consumer="stationd",
            config={
                config.line: gpiod.LineSettings(
                    direction=gpiod.line.Direction.OUTPUT,
                    output_value=gpiod.line.Value.ACTIVE
                    if config.default == "on"
                    else gpiod.line.Value.INACTIVE,
                )
            },
        )

    @property
    def value(self) -> gpiod.line.Value:
        return self._line.get_value(self._line.offsets[0])

    @value.setter
    def value(self, value: gpiod.line.Value) -> None:
        self._line.set_value(self._line.offsets[0], value)


class InvalidCommandError(Exception):
    """Exception raised for unrecognized or malformed commands."""
