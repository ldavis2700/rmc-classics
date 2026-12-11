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


def main(argv):
    # No arbitrary URI from env, no .env reads, no server imports.
    if len(argv) != 3:
        raise ValueError('Expected generated database, phase and strategy')
    name, phase, strategy = argv
    validate_target(URI, name)
    if phase not in ('before', 'after', 'complete') or strategy not in ('atomic', 'naive', 'unsafe_event', 'embedded_event'):
        raise ValueError('Unknown probe mode')
    from pymongo import MongoClient
    client = MongoClient(URI)
    collection = client[name]['accounts']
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


