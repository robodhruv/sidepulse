"""Short flashes and a countdown bar shown over the agent status."""
from __future__ import annotations

import math
import re
import time
from collections import deque
from dataclasses import dataclass

from .agent_colors import AGENT_LEDS, LED_COUNT, STATUS_LEDS
from .led_status import ASK_COLOR

FLASH_SECONDS = 0.7
MAX_FLASHES = 5
MAX_QUEUED = 5
FLASH_EXPIRY_SECONDS = 30.0  # Do not replay an alert long after its moment.
FLASH_GAP_SECONDS = 3.0      # The agent status always returns between alerts.
MAX_COUNTDOWN_SECONDS = 24 * 60 * 60
STEPS_PER_LED = 8            # Dims the last LED gradually without constant writes.
COUNTDOWN_COLOR = '#5090FF'
COLOR = re.compile(r'#[0-9a-fA-F]{6}\Z')
COMMANDS = ('flash', 'countdown', 'countdown_clear')


@dataclass(frozen=True)
class Flash:
    color: str
    times: int
    expires: float

    @property
    def seconds(self) -> float:
        return self.times * FLASH_SECONDS

    @property
    def program(self) -> str:
        return f'off\n{self.color} 500ms pulse\n#000000 200ms none\nrepeat {self.times}'


@dataclass(frozen=True)
class Countdown:
    id: str
    color: str
    ends_at: float  # Wall clock, so time spent asleep still counts.
    total: float

    def steps_left(self) -> int:
        fraction = min(1.0, max(0.0, (self.ends_at - time.time()) / self.total))
        return math.ceil(fraction * len(STATUS_LEDS) * STEPS_PER_LED)


class Alerts:
    """Pending alerts. The caller holds the output lock."""

    def __init__(self) -> None:
        self.flashes: deque[Flash] = deque()
        self.next_flash_at = 0.0
        self.countdown: Countdown | None = None

    def handle_command(self, command: dict) -> dict:
        kind = command['type']
        if kind == 'flash':
            color, times = _color(command, '#FFFFFF'), command.get('times', 2)
            if type(times) is not int or not 1 <= times <= MAX_FLASHES:
                raise ValueError(f'Flash times must be 1 to {MAX_FLASHES}')
            now = time.monotonic()
            self._drop_expired(now)
            same = any(flash.color == color and flash.times == times for flash in self.flashes)
            if not same and len(self.flashes) < MAX_QUEUED:
                self.flashes.append(Flash(color, times, now + FLASH_EXPIRY_SECONDS))
            return {'ok': True}
        name = command.get('id', 'default')
        if not isinstance(name, str) or not 0 < len(name) <= 128:
            raise ValueError('Invalid countdown id')
        if kind == 'countdown_clear':
            if self.countdown is not None and self.countdown.id == name:
                self.countdown = None
            return {'ok': True}
        left = _seconds(command.get('seconds_left'))
        total = _seconds(command.get('total_seconds', left))
        self.countdown = Countdown(name, _color(command, COUNTDOWN_COLOR), time.time() + left, max(left, total))
        return {'ok': True}

    def take_flash(self) -> Flash | None:
        now = time.monotonic()
        self._drop_expired(now)
        if not self.flashes or now < self.next_flash_at:
            return None
        flash = self.flashes.popleft()
        self.next_flash_at = now + flash.seconds + FLASH_GAP_SECONDS
        return flash

    def active_countdown(self) -> Countdown | None:
        if self.countdown is not None and self.countdown.ends_at <= time.time():
            self.countdown = None
        return self.countdown

    def _drop_expired(self, now: float) -> None:
        while self.flashes and self.flashes[0].expires <= now:
            self.flashes.popleft()


def countdown_program(countdown: Countdown, *, agent_colors: tuple[str | None, ...] = (),
                      needs_you: bool = False) -> str:
    """LEDs 0-5 drain toward LED 0. LEDs 7 and 6 keep the agents.

    While an agent needs the user, LED 6 pulses red-orange beside that agent's
    colour, or both pulse when its colour is unknown.
    """
    full, part = divmod(countdown.steps_left(), STEPS_PER_LED)
    leds = {led: countdown.color for led in range(full)}
    if part:
        leds[full] = _scaled(countdown.color, part / STEPS_PER_LED)
    leds.update((led, color) for led, color in zip(AGENT_LEDS, agent_colors) if color)
    pulsing = ()
    if needs_you:
        pulsing = AGENT_LEDS[1:] if leds.get(AGENT_LEDS[0]) else AGENT_LEDS
    steady = ' '.join(f'{led}:{leds.get(led, "#000000")}' for led in range(LED_COUNT) if led not in pulsing)
    if not pulsing:
        return steady
    pulse = ' '.join(f'{led}:{ASK_COLOR}' for led in pulsing)
    # Start the pulse from black, never from a colour left by an earlier pattern.
    dark = ' '.join(f'{led}:#000000' for led in pulsing)
    return f'{steady} {dark}\n{pulse} 900ms pulse\nrepeat'


def _color(command: dict, default: str) -> str:
    color = command.get('color', default)
    if not isinstance(color, str) or not COLOR.match(color):
        raise ValueError('Color must look like #RRGGBB')
    return color.upper()


def _seconds(value: object) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= MAX_COUNTDOWN_SECONDS:
        raise ValueError('Invalid countdown duration')
    return float(value)


def _scaled(color: str, factor: float) -> str:
    return '#' + ''.join(f'{round(int(color[i:i + 2], 16) * factor):02X}' for i in (1, 3, 5))
