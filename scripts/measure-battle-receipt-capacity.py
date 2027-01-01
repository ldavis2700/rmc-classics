#!/usr/bin/env python3
"""Offline synthetic BSON sizing; never connects to a database or chooses limits.

Run with the backend's pymongo dependency installed. Counts are hypothetical
retained entries, not active games, traffic, deployed capacity or actual costs.
Full user documents, indexes, replication and other journals are excluded.
"""
import argparse
import json
from uuid import UUID
from bson import BSON

def measure(count):
    if type(count) is not int or not 0 <= count <= 20000:
        raise ValueError("Synthetic count must be between 0 and 20000")
    requests, receipts = {}, {}
    for index in range(count):
        request = str(UUID(int=index * 2 + 1, version=4))
        completion = str(UUID(int=index * 2 + 2, version=4))
        requests[request] = {"version": 1, "completion_id": completion}
        # An int64 award exercises the larger numeric representation. Not a
        # permitted award amount or a bound on unrelated user profile fields.
        receipts[completion] = {"version": 1, "completion_id": completion,
                                "won": True, "xp_gained": 2**63 - 1}
    document = {"battle_create_requests": requests, "battle_reward_receipts": receipts}
    size = len(BSON.encode(document))
    return {"synthetic_entries_per_journal": count, "combined_embedded_bson_bytes": size,
            "increment_over_empty_bytes": size - len(BSON.encode({
                "battle_create_requests": {}, "battle_reward_receipts": {}}))}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("counts", nargs="*", type=int, default=[0, 8, 128, 1024, 8192])
    args = parser.parse_args()
    print(json.dumps({"scope": "synthetic journal fields only; not production capacity",
                      "measurements": [measure(n) for n in args.counts]}, indent=2))

if __name__ == "__main__":
    main()
