import pytest
from helpers import run

from breathmon.config import Config
from breathmon.monitor import Monitor, State
from breathmon.processing import Estimate
from breathmon.sources import Segment


def first(statuses, state, after=0.0):
    return next((s for s in statuses if s.state == state and s.t >= after), None)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_false_alarm_during_normal_breathing(seed):
    _, st, mon = run([Segment("breathing", 180, bpm=42)], seed=seed)
    assert not any(s.alarm for s in st)
    assert sum(s.state == State.BREATHING for s in st if s.t > 12) > 0.95 * len([s for s in st if s.t > 12])
    assert not mon.events


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_alarm_when_breathing_stops(seed):
    cfg = Config()
    stop_at = 60
    _, st, mon = run([Segment("breathing", stop_at, bpm=40), Segment("apnea", 45)], cfg, seed=seed)
    alarm = first(st, State.NO_BREATHING)
    assert alarm is not None
    delay = alarm.t - stop_at
    # Not before the configured time, and at most a few seconds of
    # detection lag on top of it.
    assert cfg.monitor.no_breathing_alarm_s <= delay <= cfg.monitor.no_breathing_alarm_s + 8
    assert any(ev.kind == "alarm_start" for ev in mon.events)


def test_short_pause_does_not_alarm():
    # Newborns pause for a few seconds now and then (periodic breathing).
    _, st, _ = run([Segment("breathing", 40), Segment("apnea", 8), Segment("breathing", 40)], seed=4)
    assert not any(s.alarm for s in st)
    assert first(st, State.CHECKING) is not None


def test_alarm_clears_when_breathing_resumes():
    _, st, mon = run(
        [Segment("breathing", 30), Segment("apnea", 35), Segment("breathing", 40)], seed=5
    )
    alarm = first(st, State.NO_BREATHING)
    assert alarm is not None
    assert first(st, State.BREATHING, after=alarm.t) is not None
    assert [e.kind for e in mon.events] == ["alarm_start", "alarm_end"]


def test_movement_counts_as_alive():
    _, st, _ = run([Segment("breathing", 30), Segment("motion", 6), Segment("breathing", 30)], seed=1)
    assert first(st, State.MOVING) is not None
    assert not any(s.alarm for s in st)


def test_empty_crib_alarms():
    # With nobody in range there is no breathing to see; the monitor must not
    # pretend otherwise. (A "paused" mode for an empty crib comes with the app.)
    _, st, _ = run([Segment("empty", 50)], seed=2)
    assert first(st, State.NO_BREATHING) is not None


def test_sensor_fault_and_recovery():
    mon = Monitor(Config().monitor)
    e = Estimate(t=100.0, warmup=1.0, bpm=40.0, peak_bpm=40.0, snr=500, motion=2, amplitude=0.2, moving=False)
    assert mon.update(e).state == State.BREATHING
    f = mon.sensor_fault(101.0, "no data for 3 s")
    assert f.state == State.SENSOR_FAULT and f.alarm
    # Recovery resets the quiet timer instead of alarming immediately.
    e2 = Estimate(t=200.0, warmup=1.0, bpm=None, peak_bpm=None, snr=1, motion=2, amplitude=0.0, moving=False)
    assert mon.update(e2).state == State.CHECKING
    assert [ev.kind for ev in mon.events] == ["sensor_fault", "sensor_ok"]
