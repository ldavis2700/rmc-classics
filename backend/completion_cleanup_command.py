"""Explicit one-batch operator command; never loaded by application startup.

Invoke only against an authorized app database: python -m backend.completion_cleanup_command
--execute --limit N [--journal completion|admission]. Connection comes from MONGO_URL/DB_NAME, never printed.
No .env loading, scheduler, automatic retries, award replay or deployment occurs.
"""
import argparse
import asyncio
import json
import os
import re
from motor.motor_asyncio import AsyncIOMotorClient

if __package__:
    from .battle_completion_recovery import checkpoint_completion_cleanup
    from .battle_admission import checkpoint_admission_cleanup
else:
    from battle_completion_recovery import checkpoint_completion_cleanup
    from battle_admission import checkpoint_admission_cleanup


async def run_batch(uri, database, limit, journal="completion"):
    if journal not in ("completion", "admission"):
        raise ValueError("Unknown cleanup journal")
    client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=5000,
                                connectTimeoutMS=5000, socketTimeoutMS=10000)
    try:
        db = client[database]
        cleanup, records = ((checkpoint_admission_cleanup, db.battle_admissions)
                            if journal == "admission" else
                            (checkpoint_completion_cleanup, db.battle_completions))
        result = await asyncio.wait_for(cleanup(
            records, db.users, db.cleanup_checkpoints, limit=limit), timeout=30)
        # Public operator receipt excludes cursor, participant and connection data.
        return {key: result[key] for key in ('status', 'checked', 'invalid', 'pass_complete')}
    finally:
        client.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Run one authorized completion privacy cleanup batch')
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--limit', type=int, required=True)
    parser.add_argument('--journal', choices=('completion', 'admission'), default='completion')
    args = parser.parse_args(argv)
    if not args.execute:
        parser.error('--execute is required; no database access performed')
    if not 1 <= args.limit <= 100:
        parser.error('--limit must be between 1 and 100')
    uri, database = os.environ.get('MONGO_URL', ''), os.environ.get('DB_NAME', '')
    if (not uri.startswith(('mongodb://', 'mongodb+srv://'))
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,63}', database)
            or database.lower() in ('admin', 'local', 'config')):
        parser.error('Requires valid app MONGO_URL and DB_NAME; no database access performed')
    try:
        result = asyncio.run(run_batch(uri, database, args.limit, args.journal))
    except Exception:
        # A timeout/unknown acknowledgment can follow a committed write. The
        # next explicit invocation must read durable state; never infer rollback.
        print(json.dumps({'status': 'unverified_failure', 'retry': 'read_durable_checkpoint'}))
        return 1
    print(json.dumps(result))
    return {'checkpointed': 0, 'checkpoint_conflict': 2, 'blocked_corrupt_records': 3}.get(result['status'], 1)


if __name__ == '__main__':
    raise SystemExit(main())
