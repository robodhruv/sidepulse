import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from sidepulse.agent_colors import AgentColors
from sidepulse.alerts import Alerts, Countdown, countdown_program
from sidepulse.device_writer import validate_led_text
from sidepulse.program_status import ProgramState
from sidepulse.service import SidePulseService
from sidepulse.settings import AgentMonitorSettings, DarkHours

PRO = SimpleNamespace(device_id='pro', root=Path('/Volumes/SidePulsePro'), target=Path('/Volumes/SidePulsePro/LEDS.LED'))


@pytest.fixture
def rig(monkeypatch):
    clock = SimpleNamespace(now=100.0, settings=AgentMonitorSettings(agent_colors=AgentColors(True)))
    written = []
    monkeypatch.setattr('sidepulse.settings.load_settings', lambda: clock.settings)
    monkeypatch.setattr('sidepulse.service.load_settings', lambda: clock.settings)
    monkeypatch.setattr('sidepulse.service.write_led_program', lambda program, **_: written.append(program))
    with patch('sidepulse.service.threading.Timer'):
        service = SidePulseService()
        service.runtime.devices = [PRO]
        monkeypatch.setattr(time, 'monotonic', lambda: clock.now)

        def send(kind, **fields):
            return service.handle_command({'v': 1, 'type': kind, **fields})

        def status(state):
            service.program_state.submit({'v': 1, 'type': 'program_status', 'scope': 'one', 'status': {'state': state}})
            service.sync_outputs()
        yield SimpleNamespace(service=service, clock=clock, written=written, send=send, status=status)


def test_flash_shows_then_status_returns(rig):
    rig.status('working')
    working = rig.written[-1]
    rig.send('flash', color='#b000ff', times=2)
    assert rig.written[-1] == 'off\n#B000FF 500ms pulse\n#000000 200ms none\nrepeat 2'
    rig.clock.now += 1.0
    rig.service.sync_outputs()
    assert 'B000FF' in rig.written[-1]
    rig.clock.now += 0.5
    rig.service.sync_outputs()
    assert rig.written[-1] == working


def test_waiting_agent_is_shown_between_flashes(rig):
    rig.status('blocked')
    waiting = rig.written[-1]
    rig.send('flash', color='#0000FF', times=5)
    rig.send('flash', color='#FF0000', times=5)
    rig.clock.now += 3.6
    rig.service.sync_outputs()
    assert rig.written[-1] == waiting
    rig.clock.now += 2.5
    rig.service.sync_outputs()
    assert rig.written[-1] == waiting
    rig.clock.now += 0.6
    rig.service.sync_outputs()
    assert 'FF0000' in rig.written[-1]


def test_repeated_flashes_merge_and_old_ones_are_dropped(rig):
    rig.service.manual_pause_until = rig.clock.now + 60
    for _ in range(4):
        rig.send('flash', color='#0000FF')
    assert len(rig.service.alerts.flashes) == 1
    rig.clock.now += 61
    rig.service.sync_outputs()
    assert '0000FF 500ms' not in rig.written[-1]


def test_dark_hours_hide_flash_and_countdown(rig):
    rig.clock.settings = AgentMonitorSettings(dark_hours=DarkHours(enabled=True))
    with patch.object(DarkHours, 'is_active', return_value=True):
        rig.send('flash')
        rig.send('countdown', seconds_left=600)
    assert set(rig.written) == {'off'}


def test_countdown_keeps_agents_visible_and_clears(rig):
    rig.status('working')
    working = rig.written[-1]
    rig.send('countdown', id='meeting', seconds_left=900, total_seconds=1800)
    assert rig.written[-1].startswith('0:#0040FF 1:#0040FF 2:#0040FF 3:#000000')
    rig.status('blocked')
    assert '#FF3A00 900ms pulse' in rig.written[-1]
    rig.status('working')
    rig.send('countdown_clear', id='other')
    assert '0:#0040FF' in rig.written[-1]
    rig.send('countdown_clear', id='meeting')
    assert rig.written[-1] == working


def test_countdown_drains_evenly_and_ends(monkeypatch):
    now = 1000.0
    monkeypatch.setattr(time, 'time', lambda: now)
    alerts = Alerts()
    alerts.handle_command({'type': 'countdown', 'seconds_left': 480})
    steps = []
    for now in range(1000, 1480, 5):
        steps.append(alerts.active_countdown().steps_left())
    assert steps[0] == 48 and steps[-1] == 1
    assert steps == sorted(steps, reverse=True) and set(steps) == set(range(1, 49))
    now = 1480.0
    assert alerts.active_countdown() is None


def test_countdown_patterns_fit_the_device():
    countdown = Countdown('x', '#0040FF', time.time() + 500, 1000)
    for colors in ((), ('#FF00FF',), ('#FF00FF', '#FFFFFF'), (None, '#FFFFFF')):
        for needs_you in (False, True):
            program = countdown_program(countdown, agent_colors=colors, needs_you=needs_you)
            validate_led_text(program)
            assert ('7:#FF00FF' in program) == (colors[:1] == ('#FF00FF',))
            assert ('6:#FF3A00' in program) == needs_you


@pytest.mark.parametrize('command', [
    {'type': 'flash', 'color': 'blue'}, {'type': 'flash', 'times': 0}, {'type': 'flash', 'times': 6},
    {'type': 'flash', 'times': True}, {'type': 'countdown'}, {'type': 'countdown', 'seconds_left': -1},
    {'type': 'countdown', 'seconds_left': float('nan')}, {'type': 'countdown', 'seconds_left': 5, 'id': ''},
    {'type': 'countdown', 'seconds_left': 5, 'color': '#12'},
])
def test_bad_commands_are_rejected(command):
    alerts = Alerts()
    with pytest.raises(ValueError):
        alerts.handle_command(command)
    assert not alerts.flashes and alerts.countdown is None
