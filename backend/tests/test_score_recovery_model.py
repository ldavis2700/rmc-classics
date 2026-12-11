"""Exhaustive design-model invariants, NOT production/database acceptance."""
import importlib.util
from pathlib import Path
import sys
from copy import deepcopy
import pytest

path = Path(__file__).resolve().parents[2] / 'scripts' / 'model_score_recovery.py'
spec = importlib.util.spec_from_file_location('rmc_score_recovery_model', path)
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)


def test_all_duplicate_worker_interleavings_award_and_materialize_once():
    schedules = list(m.interleavings((3, 3)))
    assert len(schedules) == 20
    for schedule in schedules:
        s = m.run_schedule(schedule)
        assert (s.xp, len(s.receipts), len(s.events)) == (5, 1, 1), schedule


def test_all_deletion_interleavings_prevent_retained_worker_resurrection():
    schedules = list(m.interleavings((3, 3, 2)))
    assert len(schedules) == 560
    for schedule in schedules:
        s = m.run_schedule(schedule, delete=True)
        assert not s.active and not s.receipts and not s.events and s.xp == 0, schedule


@pytest.mark.parametrize('cut', range(4))
def test_restart_at_each_boundary_recovers_original_award(cut):
    worker = m.RecoveryModel()
    steps = [lambda: worker.commit('round', 'digest'),
             lambda: worker.materialize('round'), lambda: worker.reply('round', 'digest')]
    for step in steps[:cut]:
        step()
    # Only simulated durable state survives; all worker-local state is lost.
    restarted = m.RecoveryModel(worker.durable)
    restarted.commit('round', 'digest', award=999)
    restarted.materialize('round')
    # Before commit, the restart is the first actual award, not a replay.
    expected = 999 if cut == 0 else 5
    assert restarted.durable.xp == expected
    assert restarted.reply('round', 'digest') == {'award': expected}
    assert len(restarted.durable.events) == 1


def test_replay_does_not_recompute_reward_or_roll_back_newer_progress():
    model = m.RecoveryModel()
    model.commit('old', 'digest', award=5)
    model.commit('new', 'new-digest', award=20)
    assert model.commit('old', 'digest', award=999) == 'replay'
    model.materialize('old')
    assert model.reply('old', 'digest') == {'award': 5}
    assert model.durable.xp == 25


def test_mismatched_reuse_cannot_mutate_receipt_or_progress():
    model = m.RecoveryModel()
    model.commit('round', 'digest')
    before = deepcopy(model.durable)
    assert model.commit('round', 'different', award=999) == 'conflict'
    assert model.reply('round', 'different') == 'unconfirmed'
    assert model.durable == before


def test_full_capacity_rejects_new_round_without_forgetting_old_key():
    model = m.RecoveryModel(m.DurableState(capacity=1))
    model.commit('old', 'digest')
    assert model.commit('new', 'other') == 'capacity'
    assert model.commit('old', 'digest') == 'replay'
    assert model.durable.xp == 5


@pytest.mark.parametrize('cut', range(2))
def test_restart_during_deletion_cannot_restore_score_or_event(cut):
    model = m.RecoveryModel()
    model.commit('round', 'digest')
    cached = deepcopy(model.durable.receipts['round'])
    model.fence_deletion()
    if cut >= 1:
        model.finish_deletion()
    model = m.RecoveryModel(model.durable)
    assert model.commit('round', 'digest') == 'deleted'
    assert model.materialize('round', cached) == 'deleted'
    assert model.reply('round', 'digest') == 'deleted'
    model.finish_deletion()
    assert not model.durable.events and not model.durable.receipts


def test_negative_controls_show_invariants_detect_unsafe_implementations():
    duplicate = [m.run_schedule(s, duplicate_award=True) for s in m.interleavings((3, 3))]
    assert all(s.xp > 5 for s in duplicate)
    resurrected = [m.run_schedule(s, delete=True, unfenced_event=True)
                   for s in m.interleavings((3, 3, 2))]
    assert any(s.events for s in resurrected)
