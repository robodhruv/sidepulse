import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from sidepulse.agent_colors import AgentColors, agents_to_show, with_agent_leds
from sidepulse.alerts import Alerts
from sidepulse.led_status import apply_brightness, builtin_animation_program
from sidepulse.models import AgentMode
from sidepulse.program_presentation import ProgramMonitor
from sidepulse.program_status import ProgramState
from sidepulse.settings import AGENT_ANIMATION_BUILT_INS, AgentMonitorSettings, load_settings, save_settings

ON = AgentColors(enabled=True)


def snapshot(*rows):
    statuses = tuple(SimpleNamespace(provider=provider, mode=mode) for provider, mode in rows)
    return SimpleNamespace(aggregate=SimpleNamespace(mode=statuses[0].mode if rows else AgentMode.IDLE_READY),
                           statuses=statuses)


@pytest.mark.parametrize('style', [style for style in AGENT_ANIMATION_BUILT_INS if style != 'default'])
@pytest.mark.parametrize('brightness', [255, 90])
def test_every_built_in_pattern_moves_and_fits(style, brightness):
    program = apply_brightness(builtin_animation_program(style, 8), brightness)
    moved = with_agent_leds(program, ('claude', 'codex'), ON, led_count=8)
    assert moved != program
    assert len(moved.encode()) <= 512
    assert moved.count('7:') == moved.count('6:') == 1
    assert '7:#FF7038 6:#FFFFFF' in moved
    # Nothing but numbered LEDs may set a colour, or it would overwrite the agents.
    assert not re.search(r'(^|[;\n]) *(off|#)', moved)


def test_unchanged_when_disabled_idle_unknown_dot_or_unsupported():
    program = builtin_animation_program('cyan-roll', 8)
    assert with_agent_leds(program, ('claude',), AgentColors(), led_count=8) == program
    assert with_agent_leds(program, (), ON, led_count=8) == program
    assert with_agent_leds(program, ('mystery',), ON, led_count=8) == program
    assert with_agent_leds('off', ('claude',), ON, led_count=2) == 'off'
    for custom in ('#ff0000 #00ff00\nroll 2s linear\nrepeat', 'roll 1s'):
        assert with_agent_leds(custom, ('claude',), ON, led_count=8) == custom


def test_one_agent_leaves_the_second_led_dark():
    assert with_agent_leds('#00FF66', ('codex',), ON, led_count=8).startswith('7:#FFFFFF 6:#000000;0:#00FF66 1:')


def test_agent_causing_the_status_comes_first_and_order_is_stable():
    W, T, ASK, DONE = AgentMode.WORKING, AgentMode.TOOL_RUNNING, AgentMode.WAITING_FOR_INPUT, AgentMode.COMPLETED
    assert agents_to_show(snapshot(('antigravity', ASK), ('claude', W))) == ('antigravity', 'claude')
    assert agents_to_show(snapshot(('codex', T), ('claude', W))) == ('claude', 'codex')
    assert agents_to_show(snapshot(('claude', W), ('codex', T))) == ('claude', 'codex')
    assert agents_to_show(snapshot(('claude', W), ('claude', W))) == ('claude',)
    assert agents_to_show(snapshot(('codex', DONE), ('claude', AgentMode.IDLE_READY))) == ('codex',)
    assert agents_to_show(snapshot()) == ()


def test_service_writes_agent_colors(tmp_path, monkeypatch):
    from sidepulse.service import SidePulseService
    from sidepulse.program_adapter import hook_report
    monkeypatch.setattr('sidepulse.settings.load_settings', lambda: settings)
    monkeypatch.setattr('sidepulse.service.load_settings', lambda: settings)
    settings = AgentMonitorSettings(agent_colors=ON)
    written = []
    monkeypatch.setattr('sidepulse.service.write_led_program', lambda program, **_: written.append(program))
    state = ProgramState(publisher='test')
    device = SimpleNamespace(device_id='pro', root=Path('/Volumes/SidePulsePro'), target=Path('/Volumes/SidePulsePro/LEDS.LED'))
    service = SidePulseService.__new__(SidePulseService)
    service.__dict__.update(
        runtime=SimpleNamespace(devices=[device], last_battery_snapshot=None, lid_closed_led_hold_active=False),
        output_errors={}, outputs_enabled=True, ui_pause_until=0, manual_pause_until=0, animation_until=0,
        battery_preview_until=0, alerts=Alerts(), monitor=ProgramMonitor(state), last_program_by_target={})
    state.submit(hook_report('codex', {'event': {'hook_event_name': 'UserPromptSubmit', 'session_id': 'one'}}))
    service._sync_outputs()
    assert written[-1].startswith('7:#FFFFFF 6:#000000;')
    state.submit({'v': 1, 'type': 'program_status', 'scope': next(iter(state._sessions))[2], 'status': {'state': 'clear'}})
    service._sync_outputs()
    assert '7:#FFFFFF' not in written[-1]


def test_settings_round_trip_and_ignore_bad_colors(tmp_path):
    path = tmp_path / 'settings.json'
    save_settings(AgentMonitorSettings(agent_colors=AgentColors(True, {**ON.colors, 'grok': '#112233'})), path)
    assert load_settings(path).agent_colors.colors['grok'] == '#112233'
    assert load_settings(path).agent_colors.enabled
    path.write_text('{"agent_colors": {"enabled": "yes", "colors": {"claude": "pink", "codex": 4}}}')
    assert load_settings(path).agent_colors == AgentColors()
