"""Station daemon module for controlling RF amplifiers and accessories.

This module provides the main server functionality for the uniclogs-stationd
system, handling UDP commands for controlling RF amplifiers, accessories,
and other hardware components.
"""

import argparse
import logging
import tomllib
from importlib.metadata import version
from pathlib import Path
from socket import AF_INET, SOCK_DGRAM, socket
from threading import Lock, Thread

import gpiod

from . import accessory as acc
from . import amplifier as amp
from .util import Config, GPIOModel

# Module logger
logger = logging.getLogger(__name__)


def main() -> None:
    """Parse CLI args, load config, and start the daemon."""
    logging.basicConfig(
        filename='activity.log',
        format='%(asctime)s\t%(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        encoding='utf-8',
        level=logging.DEBUG,
    )

    parser = argparse.ArgumentParser(description='Station daemon controller.')
    parser.add_argument(
        '-c',
        '--config',
        default="stationd.toml",
        type=Path,
        metavar='FILE',
        help='Path to stationd.toml',
    )
    parser.add_argument(
        '-v',
        '--version',
        action='version',
        version=version('uniclogs-stationd'),
    )

    args = parser.parse_args()

    print('===============================')  # noqa: T201
    print('Station Daemon Power Management')  # noqa: T201
    print('===============================')  # noqa: T201

    with args.config.open("rb") as f:
        config = Config.model_validate(tomllib.load(f))
    StationD(config).command_listener((config.addr, config.port))


class MaxPTTError(Exception):
    """Exception raised when maximum PTT connections are exceeded.

    Prevents exceeding the configured maximum number of simultaneous PTT
    connections.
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


def norm(name: str) -> str:
    """Normalize a device name or command."""
    return name.lower().replace('-', '_')


class StationD:
    """The main station daemon server.

    Manages UDP socket communications, hardware device instances, and command
    processing for the uniclogs-stationd system.
    """

    def __init__(self, config: Config) -> None:
        """Initialize the station daemon.

        Sets hardware device instances.
        """
        ptt = ActivePTT()
        self.devices: dict[str, acc.Accessory | amp.TxAmplifier] = {
            **{norm(c.name): amp.RxTxAmplifier(c, ptt) for c in config.rxtx_amplifier},
            **{norm(c.name): amp.TxAmplifier(c, ptt) for c in config.tx_amplifier},
            **{norm(c.name): acc.Accessory(c) for c in config.accessory},
            **{norm(c.name): acc.Relay(c, ptt) for c in config.guarded_relay},
        }
        self.pi_cpu = config.temp_sensor

    def command_handler(
        self, command: list[str], lock: Lock, sock: socket, client_address: tuple[str, int]
    ) -> None:
        """Handle incoming commands and route them to appropriate devices."""
        with lock:
            try:
                if device := self.devices.get(command[0]):
                    message = command_parser(device, command)
                elif len(command) == 1 and command[0] == 'gettemp':
                    message = read_temp(self.pi_cpu)
                else:
                    message = 'FAIL: Invalid Command\n'
            except PTTConflictError:
                message = f'FAIL: {" ".join(command)} PTT Conflict\n'
            except amp.MollyGuardError as e:
                message = f'Re-enter the command within the next {e.seconds} seconds to proceed\n'
            except MaxPTTError:
                message = f'Fail: {" ".join(command)} Max PTT\n'
            except InvalidCommandError:
                message = 'FAIL: Invalid Command\n'
            except NoChangeError:
                message = f'WARNING: {" ".join(command)} No Change\n'

            sock.sendto(message.encode('utf-8'), client_address)
            logger.debug('ADDRESS: %s, %s', client_address, message.strip().replace('\n', ', '))

    def command_listener(self, addr: tuple[str, int]) -> None:
        """Listen for incoming UDP commands and spawn handler threads."""
        with socket(AF_INET, SOCK_DGRAM) as sock:
            sock.bind(addr)
            lock = Lock()
            while True:
                try:
                    data, client_address = sock.recvfrom(1024)
                    command_data = norm(data.decode().strip('\n').strip('\r')).split()
                    Thread(
                        target=self.command_handler,
                        args=(command_data, lock, sock, client_address),
                        daemon=True,
                    ).start()
                except OSError:
                    logger.exception('Socket error: %s')


# Globals ----------------------------------------------------------------------


def command_parser(device: 'acc.Accessory | amp.TxAmplifier', command: list[str]) -> str:
    """Parse and execute commands for hardware devices."""
    if len(command) == 3:
        # Component Status command
        if command[2] == 'status':
            return device.component_status(command)
        # Component On/Off command
        fxn_name = f'{command[1]}_{command[2]}'
        try:
            fxn = getattr(device, fxn_name)
        except AttributeError as error:
            raise InvalidCommandError from error
        fxn()
        return f'SUCCESS: {" ".join(command)}\n'
    # Device Status Commands
    if len(command) == 2:
        return device.device_status(command)
    raise InvalidCommandError


def read_temp(path: Path) -> str:
    """Read temperature from a persistent file handle and send response."""
    with path.open('rb', buffering=0) as o:
        temp = float(o.read()) / 1000
    return f'temp: {temp!s}\n'


# Exceptions -------------------------------------------------------------------


class PTTConflictError(Exception):
    """Exception raised when PTT operation conflicts with current state.

    The requested PTT operation cannot be performed due to conflicting hardware
    states.
    """


class InvalidCommandError(Exception):
    """Exception raised for unrecognized or malformed commands."""


class NoChangeError(Exception):
    """Exception raised when a component is commanded to its current state.

    Not really an error but it does make control flow easier
    """
