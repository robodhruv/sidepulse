"""Keep the two far-end SidePulse Pro LEDs for the agents behind the status."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .device_writer import DeviceWriteError, validate_led_text

LED_COUNT = 8
AGENT_LEDS = (7, 6)  # First agent at the far end, second beside it; one agent fills both.
STATUS_LEDS = range(6)
# Brand colours, strengthened because LEDs wash out the originals.
DEFAULT_COLORS = {
    'claude': '#FF7038',
    'codex': '#FFFFFF',
    'antigravity': '#073EFF',
}
COLOR = re.compile(r'#[0-9a-fA-F]{6}\Z')
ASSIGNMENT = re.compile(r'(\d+):(#[0-9a-fA-F]{6})\Z')


@dataclass(frozen=True)
class AgentColors:
    enabled: bool = False
    colors: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_COLORS))

    @classmethod
    def from_dict(cls, value: object) -> 'AgentColors':
        if not isinstance(value, dict):
            return cls()
        colors = dict(DEFAULT_COLORS)
        custom = value.get('colors')
        if isinstance(custom, dict):
            colors.update({str(name): color.upper() for name, color in custom.items()
                           if isinstance(color, str) and COLOR.match(color)})
        return cls(value.get('enabled') is True, colors)

    def to_dict(self) -> dict:
        return {'enabled': self.enabled, 'colors': dict(self.colors)}


def agents_to_show(snapshot) -> tuple[str, ...]:
    """Providers for the agent LEDs: those causing the status first.

    Several agents in the same state keep a fixed order, so the colours do not
    swap places each time one of them reports.
    """
    from .collector import status_counts_active
    from .led_status import LedDisplayState, display_state_for_mode

    shown = display_state_for_mode(snapshot.aggregate.mode)
    if shown == LedDisplayState.IDLE:
        return ()
    order = {name: index for index, name in enumerate(DEFAULT_COLORS)}
    ranked = sorted(
        (display_state_for_mode(row.mode) != shown, order.get(row.provider, len(order)), row.provider)
        for row in snapshot.statuses
        if display_state_for_mode(row.mode) == shown or status_counts_active(row)
    )
    return tuple(dict.fromkeys(provider for _, _, provider in ranked))[:len(AGENT_LEDS)]


def agent_led_colors(agents: tuple[str, ...], settings: AgentColors) -> tuple[str | None, ...]:
    """Colours for AGENT_LEDS. A single agent fills both."""
    colors = tuple(settings.colors.get(agent) for agent in agents)
    return colors * len(AGENT_LEDS) if len(colors) == 1 else colors


def with_agent_leds(program: str, agents: tuple[str, ...], settings: AgentColors, *, led_count: int) -> str:
    """Move a status pattern to LEDs 0-5 and light the agents on 7 and 6.

    Patterns that cannot be moved, such as rolls, are returned unchanged.
    """
    colors = agent_led_colors(agents, settings)
    if not settings.enabled or led_count != LED_COUNT or not any(colors):
        return program
    lines, pending = [], True
    for line in program.splitlines():
        text = line.strip()
        if not text or text.startswith((';', '//', '# ')) or re.match(r'(brightness|repeat)\b', text, re.I):
            lines.append(text)
            continue
        segments = []
        for segment in filter(None, (part.strip() for part in text.split(';'))):
            moved = _status_segment(segment)
            if moved is None:
                return program
            if moved:
                segments.append(moved)
        if pending:
            leds = dict(zip(AGENT_LEDS, colors))
            segments.insert(0, ' '.join(f'{led}:{leds.get(led) or "#000000"}' for led in AGENT_LEDS))
            pending = False
        if segments:
            lines.append(';'.join(segments))
    result = '\n'.join(lines)
    try:
        validate_led_text(result)
    except DeviceWriteError:
        return program
    return result


def _status_segment(segment: str) -> str | None:
    """The segment limited to the status LEDs, '' if none remain, None if unsupported."""
    words = segment.split()
    if words[0].lower() == 'off' or COLOR.match(words[0]):
        if len(words) > 1 and COLOR.match(words[1]):
            return None  # Colours listed by position.
        color = '#000000' if words[0].lower() == 'off' else words[0]
        return ' '.join([*(f'{led}:{color}' for led in STATUS_LEDS), *words[1:]])
    kept, count = [], 0
    for word in words:
        match = ASSIGNMENT.match(word)
        if match is None:
            break
        count += 1
        if int(match[1]) in STATUS_LEDS:
            kept.append(word)
    if not count:
        return None
    return ' '.join([*kept, *words[count:]]) if kept else ''
