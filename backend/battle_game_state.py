"""Staged Connect Four state persistence; no route/worker invokes this module.

Stores only the server-owned game UUID and at most 42 column choices. Participant
identity remains in battle_admissions, where deletion/cancellation is enforced.
No client board/outcome is accepted. Move persistence never awards; finalization
uses immutable outcomes and duplicate-safe award receipts. Route integration,
block cancellation, retention and signed-device validation remain gates.
"""
from pymongo.errors import DuplicateKeyError
if __package__:
    from .battle_completion_recovery import _validate
    from .battle_reward_persistence import _validate_identity
    from .battle_admission import admission_schema_valid, safety_tokens_match
else:
    from battle_completion_recovery import _validate
    from battle_reward_persistence import _validate_identity
    from battle_admission import admission_schema_valid, safety_tokens_match


def replay_moves(moves):
    """Derive board/turn/outcome from a bounded legal alternating move history."""
    if type(moves) is not list or len(moves) > 42:
        raise ValueError('Invalid move history')
    board = [[0] * 7 for _ in range(6)]
    winner = None
    ended = False
    for index, col in enumerate(moves):
        if ended or type(col) is not int or not 0 <= col < 7:
            raise ValueError('Invalid move history')
        row = next((r for r in range(5, -1, -1) if board[r][col] == 0), None)
        if row is None:
            raise ValueError('Invalid move history')
        marker = 1 + index % 2
        board[row][col] = marker
        for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
            for r in range(6):
                for c in range(7):
                    if all(0 <= r + k*dr < 6 and 0 <= c + k*dc < 7
                           and board[r + k*dr][c + k*dc] == marker for k in range(4)):
                        winner = 'host' if marker == 1 else 'guest'
        ended = winner is not None or index == 41
    return {'board': board, 'revision': len(moves), 'status': 'ended' if ended else 'playing',
            'winner': winner, 'turn': None if ended else ('host' if len(moves) % 2 == 0 else 'guest')}


async def _active_identity(admissions, users, completion_id, user_id):
    journal = await admissions.find_one({'_id': completion_id})
    if not admission_schema_valid(journal) or journal['status'] != 'admitted':
        return None
    try:
        _validate(completion_id, journal['host_id'], journal['guest_id'], None)
    except ValueError:
        return None
    if user_id not in (journal['host_id'], journal['guest_id']):
        return None
    accounts = []
    for uid, other in ((journal['host_id'], journal['guest_id']), (journal['guest_id'], journal['host_id'])):
        account = await users.find_one({'id': uid, 'account_deletion_pending': {'$ne': True}})
        if account is None or other in (account.get('blocked_user_ids') or []):
            return None
        accounts.append(account)
    if not safety_tokens_match(journal, accounts):
        return None
    return journal


async def persist_battle_move(states, admissions, users, completion_id, user_id, expected_revision, col):
    """Persist one authorized turn using a snapshot CAS; retries use same revision.

    Authentication is the caller's responsibility; user_id must come from the
    authenticated principal. Conflicting/stale requests are never auto-rebased.
    Unknown acknowledgment propagates: explicit retry reads persisted history.
    Journal and state writes are NOT a transaction. Recheck admission/accounts
    after writing; a deletion/block race may leave a non-personal move, but returns
    inactive and never awards. Finalization must independently enforce its gates.
    """
    _validate_identity(user_id, completion_id, 1)
    if type(expected_revision) is not int or not 0 <= expected_revision < 42:
        raise ValueError('Invalid revision')
    if type(col) is not int or not 0 <= col < 7:
        raise ValueError('Invalid column')
    journal = await _active_identity(admissions, users, completion_id, user_id)
    if journal is None:
        return {'status': 'inactive'}
    role = 'host' if user_id == journal['host_id'] else 'guest'
    if role != ('host' if expected_revision % 2 == 0 else 'guest'):
        return {'status': 'wrong_turn'}
    document = await states.find_one({'_id': completion_id})
    if document is None:
        # Never create a game from a stale noninitial turn.
        if expected_revision != 0:
            return {'status': 'revision_conflict'}
        try:
            await states.insert_one({'_id': completion_id, 'version': 1, 'moves': []})
        except DuplicateKeyError:
            pass
        document = await states.find_one({'_id': completion_id})
    if (not isinstance(document, dict) or set(document) != {'_id', 'version', 'moves'}
            or type(document.get('version')) is not int or document['version'] != 1):
        return {'status': 'corrupt_state'}
    try:
        current = replay_moves(document['moves'])
    except ValueError:
        return {'status': 'corrupt_state'}
    if current['revision'] > expected_revision:
        result = {'status': 'replayed' if document['moves'][expected_revision] == col else 'revision_conflict'}
    elif current['revision'] != expected_revision:
        result = {'status': 'revision_conflict'}
    elif current['status'] == 'ended':
        result = {'status': 'ended'}
    else:
        try:
            replay_moves(document['moves'] + [col])
        except ValueError:
            return {'status': 'illegal_move'}
        saved = await states.update_one(document, {'$set': {'moves': document['moves'] + [col]}})
        result = {'status': 'persisted' if saved.matched_count == 1 else 'revision_conflict'}
    if await _active_identity(admissions, users, completion_id, user_id) != journal:
        return {'status': 'inactive'}
    return result


async def finalize_battle(states, admissions, completions, users, completion_id, user_id, calculate, *, receipt_limit):
    """Staged ended-history -> immutable outcome -> duplicate-safe awards.

    Caller authenticates user_id and supplies the trusted reward calculator.
    No caller outcome/board is accepted. No live route/worker invokes this.
    Existing completion membership allows a surviving player to finish recovery
    after the other account's deletion; deleted identities are never restored.
    Exceptions propagate; retries must use the SAME server-owned game UUID.
    """
    if __package__:
        from .battle_completion_recovery import record_completion, recover_completion
    else:
        from battle_completion_recovery import record_completion, recover_completion
    _validate_identity(user_id, completion_id, receipt_limit)
    if await users.find_one({'id': user_id, 'account_deletion_pending': {'$ne': True}}) is None:
        return {'status': 'inactive'}
    existing = await completions.find_one({'_id': completion_id})
    journal = None
    if existing is None:
        journal = await _active_identity(admissions, users, completion_id, user_id)
        if journal is None:
            return {'status': 'inactive'}
    else:
        if (set(existing) != {'_id', 'version', 'host_id', 'guest_id', 'winner'}
                or type(existing.get('version')) is not int or existing['version'] != 1):
            return {'status': 'corrupt_completion'}
        try:
            _validate(completion_id, existing['host_id'], existing['guest_id'], existing['winner'], allow_redacted=True)
        except ValueError:
            return {'status': 'corrupt_completion'}
        if user_id not in (existing['host_id'], existing['guest_id']):
            return {'status': 'inactive'}
        journal = await admissions.find_one({'_id': completion_id})
        if not admission_schema_valid(journal) or journal['status'] not in ('admitted', 'cancelled'):
            return {'status': 'inactive'}
        try:
            _validate(completion_id, journal['host_id'], journal['guest_id'], None,
                      allow_redacted=journal['status'] == 'cancelled')
        except ValueError:
            return {'status': 'inactive'}
        # Cancellation stops gameplay and creation of NEW outcomes. An existing
        # immutable completion may still settle accrued XP exactly once after a
        # block; it cannot reopen the admission. Membership, participant binding
        # and the ended history/winner are still verified below. Without an
        # existing completion the active-admission gate above remains mandatory.
        for field in ('host_id', 'guest_id'):
            if existing[field] is not None and journal[field] is not None and existing[field] != journal[field]:
                return {'status': 'identity_conflict'}
    document = await states.find_one({'_id': completion_id})
    if document is None:
        return {'status': 'missing_state'}
    if (set(document) != {'_id', 'version', 'moves'}
            or type(document.get('version')) is not int or document['version'] != 1):
        return {'status': 'corrupt_state'}
    try:
        state = replay_moves(document['moves'])
    except ValueError:
        return {'status': 'corrupt_state'}
    if state['status'] != 'ended':
        return {'status': 'not_ended'}
    if existing is not None and existing['winner'] != state['winner']:
        return {'status': 'identity_conflict'}
    if existing is None:
        # Reading durable history yields to concurrent block/deletion cleanup.
        # Do not turn that stale entry-gate snapshot into a NEW completion.
        # This is a pre-write revalidation, not a cross-collection transaction;
        # atomic authorization/insert fencing remains required before live use.
        if await _active_identity(admissions, users, completion_id, user_id) != journal:
            return {'status': 'inactive'}
        result = await record_completion(completions, completion_id,
            journal['host_id'], journal['guest_id'], state['winner'], users=users)
        if result['status'] != 'recorded':
            return result
    # Sequential participant awards have durable receipts. A crash between them
    # leaves a recoverable partial result, never a reason to repeat live awards.
    return await recover_completion(completions, users, completion_id, calculate, receipt_limit=receipt_limit)
