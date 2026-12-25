"""Idempotent block-request audit materialization for the block HTTP route.

Caller must recover the SAME trusted, durably persisted report UUID and payload
for retries. The route reserves this identity before auditing and applying the block.
No provider access, background worker, migration or new index is introduced.
"""
from copy import deepcopy
from datetime import datetime
from uuid import UUID
from pymongo.errors import DuplicateKeyError


async def retain_block_audit_once(db, report, deleted_ref):
    fields = {'id', 'reporter_user_id', 'reported_user_id', 'context',
              'status', 'reason', 'created_at'}
    if not isinstance(report, dict) or set(report) != fields:
        raise ValueError('Requires the original block audit payload')
    if any(not isinstance(report[field], str) or not report[field].strip() for field in fields):
        raise ValueError('Block audit fields must be nonempty strings')
    if report['status'] != 'open':
        raise ValueError('Recovered intent must retain its original open status')
    try:
        created_at = datetime.fromisoformat(report['created_at'])
    except ValueError as exc:
        raise ValueError('Invalid original audit timestamp') from exc
    if created_at.tzinfo is None or created_at.utcoffset() is None:
        raise ValueError('Original audit timestamp must include a timezone')
    report_id = report.get('id')
    parsed = UUID(report_id)
    if str(parsed) != report_id or parsed.version != 4 or report.get('context') != 'block':
        raise ValueError('Requires a trusted block report UUID4')
    if '_id' in report:
        raise ValueError('Caller cannot supply storage identity')
    # Mongo's existing primary-key uniqueness arbitrates concurrent retries.
    key = 'block-audit:' + report_id
    document = deepcopy(report)
    try:
        await db.safety_reports.update_one({'_id': key}, {'$setOnInsert': document}, upsert=True)
    except DuplicateKeyError:
        # Only an already-persisted same primary key is a successful replay.
        if await db.safety_reports.find_one({'_id': key}) is None:
            raise
    stored = await db.safety_reports.find_one({'_id': key})
    if not stored or stored.get('id') != report_id:
        raise RuntimeError('Audit persistence not confirmed')
    for field in ('reporter_user_id', 'reported_user_id'):
        if stored.get(field) not in (report[field], deleted_ref(report[field])):
            raise ValueError('Audit identity conflicts with persisted report')
    # Replay never resets resolution or restores personal IDs after deletion.
    for field, flag in (('reporter_user_id', 'reporter_user_deleted'),
                        ('reported_user_id', 'reported_user_deleted')):
        uid = report[field]
        current = await db.users.find_one({'id': uid}, {'account_deletion_pending': 1})
        if not current or current.get('account_deletion_pending'):
            await db.safety_reports.update_one({'_id': key, field: uid},
                {'$set': {field: deleted_ref(uid), flag: True}})
    return report_id
