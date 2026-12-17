"""Executable design model, NOT a database adapter or production recovery tool.

Atomic transitions below are assumptions to validate against a future adapter.
The current server does NOT implement them. No network, database or .env access.
"""
from copy import deepcopy
from dataclasses import dataclass, field


@dataclass
class DurableState:
    active: bool = True
    pending_deletion: bool = False
    xp: int = 0
    receipts: dict = field(default_factory=dict)
    events: dict = field(default_factory=dict)
    capacity: int = 4
    acceptance_epoch: int = 0


class RecoveryModel:
    def __init__(self, durable=None, *, duplicate_award=False, unfenced_event=False):
        self.durable = deepcopy(durable) if durable is not None else DurableState()
        self.duplicate_award = duplicate_award
        self.unfenced_event = unfenced_event

    def commit(self, key, digest, award=5):
        """ASSUMED atomic live-account check + progress + immutable receipt."""
        s = self.durable
        if not s.active or s.pending_deletion:
            return 'deleted'
        old = s.receipts.get(key)
        if old:
            if old['digest'] != digest:
                return 'conflict'
            if self.duplicate_award:  # Negative control: reproduce unsafe replay.
                s.xp += award
            return 'replay'
        # No eviction: blindly expiring old identities makes replay unsafe.
        if len(s.receipts) >= s.capacity:
            return 'capacity'
        s.xp += award
        s.receipts[key] = {'digest': digest, 'award': award, 'event': (key, digest)}
        return 'committed'

    def materialize(self, key, captured_receipt=None):
        """ASSUMED atomic deletion fence + deterministic event insertion.

        A real cross-collection adapter must prove this guarantee; a check then
        insert is NOT equivalent. A worker may retain a receipt across deletion.
        """
        s = self.durable
        if not self.unfenced_event and (not s.active or s.pending_deletion):
            return 'deleted'
        receipt = captured_receipt or s.receipts.get(key)
        if receipt is None:
            return 'missing'
        s.events.setdefault(key, deepcopy(receipt['event']))
        return 'materialized'

    def reply(self, key, digest):
        s = self.durable
        if not s.active or s.pending_deletion:
            return 'deleted'
        receipt = s.receipts.get(key)
        if receipt is None or receipt['digest'] != digest:
            return 'unconfirmed'
        # Original award only: never return a cached profile to overwrite newer XP.
        return {'award': receipt['award']}

    def fence_deletion(self):
        self.durable.pending_deletion = True

    def finish_deletion(self):
        s = self.durable
        if not s.pending_deletion:
            raise ValueError('Deletion must be fenced first')
        s.active = False
        s.xp = 0
        s.receipts.clear()
        s.events.clear()


def interleavings(lengths, prefix=()):
    """Enumerate every ordering while preserving each actor's step order."""
    if not any(lengths):
        yield prefix
    for actor, remaining in enumerate(lengths):
        if remaining:
            next_lengths = list(lengths)
            next_lengths[actor] -= 1
            yield from interleavings(tuple(next_lengths), prefix + (actor,))


def run_schedule(schedule, *, delete=False, **mutations):
    model = RecoveryModel(**mutations)
    positions = [0, 0, 0]
    captured = [None, None]
    for actor in schedule:
        step = positions[actor]
        positions[actor] += 1
        if actor == 2:
            if not delete:
                raise ValueError('Unexpected deletion actor')
            (model.fence_deletion if step == 0 else model.finish_deletion)()
        elif step == 0:
            model.commit('round-A', 'digest-A')
            captured[actor] = deepcopy(model.durable.receipts.get('round-A'))
        elif step == 1:
            model.materialize('round-A', captured[actor])
        else:
            model.reply('round-A', 'digest-A')
    return model.durable


class EpochRecoveryModel(RecoveryModel):
    """Abstract server-verified admission epochs; NOT a token verifier.

    The caller supplies an epoch only AFTER verifying server-issued admission
    bound to this account and round. No client epoch/timestamp is trustworthy.
    Epoch advancement plus the commit predicate must be serialized by a real
    adapter. There is no wall clock, production window or signing key here.
    """
    def __init__(self, durable=None, *, epoch=None):
        super().__init__(durable)
        if epoch is not None:
            if durable is not None or type(epoch) is not int or epoch < 0:
                raise ValueError('Only fresh state may set an initial epoch')
            self.durable.acceptance_epoch = epoch

    @property
    def epoch(self):
        return self.durable.acceptance_epoch

    def commit_admitted(self, key, digest, verified_epoch, award=5):
        if not self.durable.active or self.durable.pending_deletion:
            return 'deleted'
        if type(verified_epoch) is not int or verified_epoch < 0:
            return 'invalid'
        if verified_epoch < self.epoch:
            return 'expired'
        if verified_epoch > self.epoch:
            return 'unissued'
        return self.commit((verified_epoch, key), digest, award)

    def advance_epoch(self, next_epoch):
        """ASSUMED durable monotonic admission fence, before receipt cleanup."""
        if type(next_epoch) is not int or next_epoch <= self.epoch:
            raise ValueError('Epoch must advance monotonically')
        self.durable.acceptance_epoch = next_epoch

    def collect_expired_materialized_receipts(self):
        """Only after the fence; preserve events needed by ranking readers.

        Incomplete events retain their receipts. This deliberately does not
        promise a storage bound or authorize dropping unmaterialized events.
        """
        s = self.durable
        removed = []
        for key in list(s.receipts):
            if key[0] < self.epoch and key in s.events:
                del s.receipts[key]
                removed.append(key)
        return removed
