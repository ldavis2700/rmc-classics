"""Disposable MongoDB design probe; never used by the production API.

Tests only a bounded single-document progress/receipt write. Does NOT implement
real scoring, event materialization, retention, auth or production migration.
"""
import os
import re
import sys

URI = 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'


def validate_target(uri, name):
    if uri != URI or not re.fullmatch(r'rmc_score_probe_[0-9a-f]{32}', name):
        raise ValueError('Requires exact disposable loopback probe target')


def commit(collection, account, key, digest):
    """One-document CAS; no upsert, eviction or automatic new key on failure."""
    result = collection.update_one(
        {'_id': account, 'deleting': False,
         'receipts': {'$not': {'$elemMatch': {'key': key}}},
         'receipts.3': {'$exists': False}},
        {'$inc': {'xp': 5}, '$push': {'receipts': {'key': key, 'digest': digest, 'award': 5}}})
    if result.matched_count:
        return 'committed'
    current = collection.find_one({'_id': account, 'deleting': False})
    if current is None:
        return 'deleted'
    for receipt in current['receipts']:
        if receipt['key'] == key:
            return 'replay' if receipt['digest'] == digest else 'conflict'
    return 'capacity'



def commit_epoch(collection, account, key, digest, verified_epoch):
    """Disposable probe only; assumes account/round-bound server verification.

    No token verifier, clock, expiry policy or production integration. Predicate
    and award share one write so an old admission cannot pass a newer fence.
    """
    if type(verified_epoch) is not int or verified_epoch < 0:
        return 'invalid'
    result = collection.update_one(
        {'_id': account, 'deleting': False, 'acceptance_epoch': verified_epoch,
         'receipts': {'$not': {'$elemMatch': {'key': key, 'epoch': verified_epoch}}},
         'receipts.3': {'$exists': False}},
        {'$inc': {'xp': 5}, '$push': {'receipts': {
            'key': key, 'digest': digest, 'award': 5, 'epoch': verified_epoch}}})
    if result.matched_count:
        return 'committed'
    current = collection.find_one({'_id': account, 'deleting': False})
    if current is None:
        return 'deleted'
    epoch = current.get('acceptance_epoch')
    if type(epoch) is not int:
        return 'uninitialized'
    if verified_epoch != epoch:
        return 'expired' if verified_epoch < epoch else 'unissued'
    for receipt in current['receipts']:
        if receipt['key'] == key and receipt.get('epoch') == verified_epoch:
            return 'replay' if receipt['digest'] == digest else 'conflict'
    return 'capacity'


def advance_epoch(collection, account, expected, next_epoch):
    """CAS fence only, no receipt deletion, no account upsert."""
    if (type(expected) is not int or type(next_epoch) is not int
            or expected < 0 or next_epoch <= expected):
        raise ValueError('Epoch must advance monotonically')
    return bool(collection.update_one(
        {'_id': account, 'deleting': False, 'acceptance_epoch': expected},
        {'$set': {'acceptance_epoch': next_epoch}}).matched_count)




def persist_authorized_round(collection, account, authorization_id, game, expected_epoch):
    """Disposable probe: one durable round per trusted server authorization.

    Authorization ID and expected epoch MUST come from server-side admission
    policy, never arbitrary client input. Retry with the same authorization;
    never replace it after an ambiguous write. No signing, upsert, eviction or
    cleanup. Capacity four is a test bound, not a production launch policy.
    """
    from uuid import uuid4
    if (any(type(v) is not str or not v or v.strip() != v or len(v) > limit
            for v, limit in ((account,128),(authorization_id,128),(game,64)))
            or type(expected_epoch) is not int or not 0 <= expected_epoch <= 2**63 - 1):
        raise ValueError('Invalid trusted round authorization')
    record = {'authorization_id':authorization_id, 'round_id':str(uuid4()),
              'game':game, 'epoch':expected_epoch}
    result = collection.update_one(
        {'_id':account, 'deleting':False, 'acceptance_epoch':expected_epoch,
         'round_admissions':{'$not':{'$elemMatch':{'authorization_id':authorization_id}}},
         'round_admissions.3':{'$exists':False}},
        {'$push':{'round_admissions':record}})
    if result.matched_count:
        return {'status':'created','record':record}
    current = collection.find_one({'_id':account,'deleting':False})
    if current is None:
        return {'status':'deleted'}
    current_epoch = current.get('acceptance_epoch')
    if type(current_epoch) is not int or not 0 <= current_epoch <= 2**63 - 1:
        return {'status':'uninitialized'}
    records = current.get('round_admissions', [])
    if type(records) is not list or any(type(r) is not dict for r in records):
        return {'status':'invalid'}
    matches = [r for r in records if r.get('authorization_id') == authorization_id]
    if len(matches) > 1:
        return {'status':'invalid'}
    if matches:
        original = matches[0]
        if type(original.get('epoch')) is not int or not 0 <= original['epoch'] <= 2**63 - 1:
            return {'status':'invalid'}
        if original.get('game') != game:
            return {'status':'conflict'}
        if original.get('epoch') != current_epoch:
            return {'status':'expired'}
        # Caller cannot switch a persisted authorization to another epoch.
        if original.get('epoch') != expected_epoch:
            return {'status':'conflict'}
        return {'status':'recovered','record':original}
    if expected_epoch != current_epoch:
        return {'status':'expired' if expected_epoch < current_epoch else 'unissued'}
    return {'status':'capacity'}


def recover_round_admission(collection, account, round_id, game, sign_admission):
    """Read-only disposable probe: recover an existing server-issued round.

    The records must come from trusted server issuance, not a request body.
    No minting, upsert, epoch refresh, cleanup or key access happens here. The
    caller supplies its isolated signer. A concurrent deletion/epoch change
    after this snapshot still MUST be fenced by commit_epoch at the write.
    This is not a round issuance endpoint or a production persistence schema.
    """
    current = collection.find_one({'_id': account, 'deleting': False})
    if current is None:
        return {'status': 'deleted'}
    epoch = current.get('acceptance_epoch')
    if type(epoch) is not int or not 0 <= epoch <= 2**63 - 1:
        return {'status': 'uninitialized'}
    records = current.get('round_admissions', [])
    if type(records) is not list or any(type(r) is not dict for r in records):
        return {'status': 'invalid'}
    matches = [r for r in records if r.get('round_id') == round_id]
    if not matches:
        return {'status': 'missing'}
    if len(matches) != 1:
        return {'status': 'invalid'}
    record = matches[0]
    original_epoch = record.get('epoch')
    if type(original_epoch) is not int or not 0 <= original_epoch <= 2**63 - 1:
        return {'status': 'invalid'}
    if record.get('game') != game:
        return {'status': 'conflict'}
    if original_epoch != epoch:
        return {'status': 'expired' if original_epoch < epoch else 'unissued'}
    return {'status': 'ready', 'token': sign_admission(
        account, round_id, game, original_epoch)}


def main(argv):
    # No arbitrary URI from env, no .env reads, no server imports.
    if len(argv) != 3:
        raise ValueError('Expected generated database, phase and strategy')
    name, phase, strategy = argv
    validate_target(URI, name)
    if phase not in ('before', 'after', 'complete') or strategy not in ('atomic', 'naive', 'unsafe_event', 'embedded_event', 'epoch'):
        raise ValueError('Unknown probe mode')
    from pymongo import MongoClient
    client = MongoClient(URI)
    collection = client[name]['accounts']
    if strategy == 'epoch':
        # Fixed synthetic admission epoch 0; never refreshed from a client value
        # or from the account's new epoch after the barrier.
        print('READY', flush=True)
        if sys.stdin.readline().strip() != 'continue':
            raise ValueError('Missing isolated test barrier')
        commit_epoch(collection, 'fixture-A', 'round-A', 'digest-A', 0)
        if phase == 'after':
            os._exit(77)
        client.close()
        return
    if strategy in ('unsafe_event', 'embedded_event'):
        # Compare separate-insert negative control with embedded materialization.
        # Both intentionally retain the initial snapshot across the test barrier.
        account = collection.find_one({'_id': 'fixture-A', 'deleting': False})
        if not account:
            client.close()
            return
        receipt = next(r for r in account['receipts'] if r['key'] == 'round-A')
        print('READY', flush=True)
        if sys.stdin.readline().strip() != 'continue':
            raise ValueError('Missing isolated test barrier')
        if strategy == 'embedded_event':
            # Alternative probe: materialize within the existing account receipt.
            # Deletion and the conditional update share one document; no upsert
            # and no secondary event write can recreate deleted account data.
            collection.update_one(
                {'_id': 'fixture-A', 'deleting': False,
                 'receipts': {'$elemMatch': {'key': 'round-A', 'digest': receipt['digest']}}},
                {'$set': {'receipts.$.materialized': True}})
        else:
            client[name]['events'].update_one(
                {'_id': 'fixture-A:round-A'},
                {'$setOnInsert': {'account_id': 'fixture-A', 'digest': receipt['digest'], 'award': receipt['award']}},
                upsert=True)
        if phase == 'after':
            # Abrupt loss before a compensating post-insert check/cleanup.
            os._exit(77)
        client.close()
        return
    if phase == 'before':
        os._exit(77)
    if strategy == 'atomic':
        commit(collection, 'fixture-A', 'round-A', 'digest-A')
    else:
        # Negative control: separate writes leave progress without a receipt.
        if not collection.find_one({'_id': 'fixture-A', 'receipts.key': 'round-A'}):
            collection.update_one({'_id': 'fixture-A', 'deleting': False}, {'$inc': {'xp': 5}})
            if phase == 'after':
                os._exit(77)
            collection.update_one({'_id': 'fixture-A', 'deleting': False},
                                  {'$push': {'receipts': {'key': 'round-A', 'digest': 'digest-A', 'award': 5}}})
    if phase == 'after':
        os._exit(77)
    client.close()


if __name__ == '__main__':
    main(sys.argv[1:])


