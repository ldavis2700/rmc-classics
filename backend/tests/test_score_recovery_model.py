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


def test_expired_admission_stays_rejected_after_receipt_removal():
    model = m.EpochRecoveryModel()
    assert model.commit_admitted('round', 'digest', 0) == 'committed'
    assert model.commit_admitted('round', 'digest', 0) == 'replay'
    model.materialize((0, 'round'))
    model.advance_epoch(1)
    assert model.commit_admitted('round', 'digest', 0) == 'expired'
    assert model.collect_expired_materialized_receipts() == [(0, 'round')]
    assert model.commit_admitted('round', 'digest', 0) == 'expired'
    assert model.durable.xp == 5 and len(model.durable.events) == 1


def test_delayed_worker_must_recheck_epoch_at_atomic_commit():
    model = m.EpochRecoveryModel()
    captured_epoch = model.epoch
    model.advance_epoch(1)
    before = deepcopy(model.durable)
    assert model.commit_admitted('late', 'digest', captured_epoch) == 'expired'
    assert model.durable == before
    assert model.commit_admitted('new', 'digest', 1) == 'committed'


def test_expiry_does_not_drop_unmaterialized_event_or_bypass_capacity():
    model = m.EpochRecoveryModel(m.DurableState(capacity=1))
    model.commit_admitted('old', 'digest', 0)
    model.advance_epoch(1)
    assert model.collect_expired_materialized_receipts() == []
    assert model.commit_admitted('new', 'digest', 1) == 'capacity'
    model.materialize((0, 'old'))
    model.collect_expired_materialized_receipts()
    assert model.commit_admitted('new', 'digest', 1) == 'committed'
    assert model.durable.events[(0, 'old')] == ((0, 'old'), 'digest')


@pytest.mark.parametrize('invalid', [-1, True, '1', None, 1.0])
def test_invalid_admission_epoch_cannot_mutate_state(invalid):
    model = m.EpochRecoveryModel()
    before = deepcopy(model.durable)
    assert model.commit_admitted('round', 'digest', invalid) == 'invalid'
    assert model.durable == before


def test_future_epoch_and_fence_rollback_are_rejected():
    model = m.EpochRecoveryModel(epoch=2)
    assert model.commit_admitted('round', 'digest', 3) == 'unissued'
    for value in [2, 1, -1, True]:
        with pytest.raises(ValueError):
            model.advance_epoch(value)
    assert model.epoch == 2 and model.durable.xp == 0


def test_restart_must_restore_durable_epoch_and_deletion_fence():
    model = m.EpochRecoveryModel()
    model.commit_admitted('round', 'digest', 0)
    model.materialize((0, 'round'))
    model.advance_epoch(1)
    model.collect_expired_materialized_receipts()
    restarted = m.EpochRecoveryModel(model.durable)
    assert restarted.commit_admitted('round', 'digest', 0) == 'expired'
    restarted.fence_deletion()
    assert restarted.commit_admitted('new', 'digest', 1) == 'deleted'
    restarted.finish_deletion()
    assert not restarted.durable.receipts and not restarted.durable.events


def test_client_controlled_epoch_negative_control_can_reaward_old_round():
    model = m.EpochRecoveryModel()
    model.commit_admitted('old', 'digest', 0)
    model.materialize((0, 'old'))
    model.advance_epoch(1)
    model.collect_expired_materialized_receipts()
    # Deliberately violate the verifier precondition by accepting a client epoch.
    # This demonstrates why a client timestamp/new epoch is NOT authorization.
    assert model.commit_admitted('old', 'digest', 1) == 'committed'
    assert model.durable.xp == 10


def run_expiry_schedule(schedule, restart_at, *, ignore_expiry=False):
    """Abstract atomic steps only; no claim about MongoDB serialization."""
    model = m.EpochRecoveryModel()
    positions = [0, 0, 0]
    committed = False
    for boundary, actor in enumerate(schedule):
        if boundary == restart_at:
            model = m.EpochRecoveryModel(model.durable)
        step = positions[actor]
        positions[actor] += 1
        if actor == 2:
            if step == 0:
                model.advance_epoch(1)
            else:
                model.collect_expired_materialized_receipts()
        elif step == 0:
            # Both workers retain the same previously verified epoch-zero admission.
            result = (model.commit((0, 'round'), 'digest') if ignore_expiry else
                      model.commit_admitted('round', 'digest', 0))
            committed = committed or result == 'committed'
        elif step == 1:
            model.materialize((0, 'round'))
        else:
            reply = model.reply((0, 'round'), 'digest')
            assert reply in ({'award': 5}, 'unconfirmed')
        # Each intermediate state matters, including after one worker's reply.
        assert model.durable.xp == (5 if committed else 0), f'duplicate award: {schedule}'
        assert len(model.durable.events) <= 1, schedule
    if restart_at == len(schedule):
        model = m.EpochRecoveryModel(model.durable)
    assert len(model.durable.events) == int(committed), schedule
    return model


@pytest.mark.parametrize('restart_at', range(9))
def test_all_expiry_cleanup_retry_orderings_survive_each_restart_boundary(restart_at):
    schedules = list(m.interleavings((3, 3, 2)))
    assert len(schedules) == 560
    for schedule in schedules:
        model = run_expiry_schedule(schedule, restart_at)
        assert model.epoch == 1
        events = deepcopy(model.durable.events)
        xp = model.durable.xp
        # A final collection may remove receipts whose events completed after
        # the scheduled collector. Ranking events must remain intact.
        model.collect_expired_materialized_receipts()
        assert not model.durable.receipts
        assert model.durable.events == events
        assert model.commit_admitted('round', 'digest', 0) == 'expired'
        assert model.durable.xp == xp
        assert model.durable.events == events


def test_expiry_schedule_negative_control_detects_reaward_after_cleanup():
    # First worker finishes, fence and cleanup run, then an old retry arrives.
    # Bypassing expiry deliberately exposes the unsafe missing-receipt path.
    with pytest.raises(AssertionError, match='duplicate award'):
        run_expiry_schedule((0, 0, 0, 2, 2, 1, 1, 1), 5, ignore_expiry=True)
