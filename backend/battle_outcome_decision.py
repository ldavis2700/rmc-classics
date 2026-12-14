"""First-write-wins terminal decision for block cleanup/staged finalization.

Trusted callers must authenticate membership and check admission/safety tokens.
This collection orders cancellation versus completion for one server-owned UUID;
it does NOT atomically authorize against users/admissions in other collections.
Block cleanup and the staged finalizer use this same collection. Live battle
routes still use the legacy path and must not be enabled for durable recovery
until identity mapping, capacity and rollback are verified. Existing immutable
completions remain earned evidence even when predating terminal decisions.
No participant IDs, credentials, timestamps, TTL, deletion or pruning are stored.
"""
from pymongo.errors import DuplicateKeyError
if __package__:
    from .battle_completion_recovery import _validate
    from .battle_game_state import replay_moves
else:
    from battle_completion_recovery import _validate
    from battle_game_state import replay_moves


def _valid(document):
    if not isinstance(document, dict) or type(document.get('version')) is not int or document['version'] != 1:
        return False
    fields = {'_id', 'version', 'status'}
    if document.get('status') == 'cancelled':
        return set(document) == fields
    if document.get('status') != 'completed' or set(document) != fields | {'moves', 'winner'}:
        return False
    try:
        state = replay_moves(document['moves'])
    except ValueError:
        return False
    return state['status'] == 'ended' and state['winner'] == document['winner']


async def _decide(decisions, document):
    # The unique _id insert is the sole decision point. Never overwrite, upsert,
    # use a process lock, or manufacture a new ID after an unknown acknowledgment.
    replayed = False
    try:
        await decisions.insert_one(document.copy())
        saved = document
    except DuplicateKeyError:
        replayed = True
        saved = await decisions.find_one({'_id': document['_id']})
    if not _valid(saved) or saved['_id'] != document['_id']:
        return {'status': 'corrupt_decision'}
    if saved['status'] == 'completed' and document['status'] == 'completed' and saved != document:
        return {'status': 'identity_conflict'}
    return {'status': saved['status'], 'winner': saved.get('winner'), 'replayed': replayed}


async def cancel_outcome(decisions, completion_id):
    """Persist cancellation, or report the completion that already won."""
    _validate(completion_id, 'identity-host', 'identity-guest', None)
    return await _decide(decisions, {'_id': completion_id, 'version': 1, 'status': 'cancelled'})


async def commit_outcome(decisions, completion_id, moves):
    """Persist a derived legal ended history, or report prior cancellation.

The caller supplies trusted stored history, never a client board or winner.
Unknown acknowledgment propagates; retry the same ID and history explicitly.
"""
    _validate(completion_id, 'identity-host', 'identity-guest', None)
    state = replay_moves(moves)
    if state['status'] != 'ended':
        raise ValueError('Ended history required')
    return await _decide(decisions, {'_id': completion_id, 'version': 1, 'status': 'completed',
                                   'moves': list(moves), 'winner': state['winner']})
