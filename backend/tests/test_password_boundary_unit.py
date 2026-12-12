"""Exercise actual registration and password helpers with real bcrypt and fake DB."""
import ast
import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
import uuid

import bcrypt

SERVER = Path(__file__).parents[1] / "server.py"


class HTTPError(Exception):
    def __init__(self, status_code, detail):
        self.status_code, self.detail = status_code, detail


class Users:
    def __init__(self):
        self.lookups = 0
        self.docs = []

    async def find_one(self, query):
        self.lookups += 1
        return None

    async def insert_one(self, doc):
        self.docs.append(doc)


def load_auth():
    nodes = []
    for node in ast.parse(SERVER.read_text()).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {
            "hash_password", "verify_password", "register"
        }:
            node.decorator_list = []
            nodes.append(node)
    users = Users()
    ns = dict(bcrypt=bcrypt, HTTPException=HTTPError, RegisterIn=object,
              db=SimpleNamespace(users=users), uuid=uuid, datetime=datetime,
              timezone=timezone, TERMS_VERSION="fixture", empty_stats=lambda: {},
              _validated_player_name=lambda name: name, public_user=lambda doc: {"id": doc["id"]},
              create_access_token=lambda *args: "synthetic-token")
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SERVER), "exec"), ns)
    return ns, users


class PasswordBoundaryTests(unittest.TestCase):
    def test_pinned_bcrypt_reproduces_suffix_collision(self):
        self.assertEqual(bcrypt.__version__, "4.1.3")
        ns, _ = load_auth()
        hashed = ns["hash_password"]("a" * 72 + "first")
        self.assertTrue(ns["verify_password"]("a" * 72 + "different", hashed))

    def test_new_accounts_reject_over_byte_limit_before_database_access(self):
        for password in ("a" * 73, "é" * 37, "🔐" * 19, "a" * 71 + "é"):
            with self.subTest(byte_length=len(password.encode("utf-8"))):
                ns, users = load_auth()
                body = SimpleNamespace(email="fixture@example.invalid", password=password,
                                       name="Fixture", accepted_terms=True)
                with self.assertRaises(HTTPError) as caught:
                    asyncio.run(ns["register"](body))
                self.assertEqual(caught.exception.status_code, 400)
                self.assertNotIn(password, caught.exception.detail)
                self.assertEqual(users.lookups, 0)
                self.assertEqual(users.docs, [])

    def test_boundary_passwords_register_and_verify_without_normalization(self):
        for password in ("a" * 72, "é" * 36, "🔐" * 18, "a" * 70 + "é", " space "):
            with self.subTest(byte_length=len(password.encode("utf-8"))):
                ns, users = load_auth()
                result = asyncio.run(ns["register"](SimpleNamespace(
                    email="fixture@example.invalid", password=password,
                    name="Fixture", accepted_terms=True)))
                self.assertEqual(result["token"], "synthetic-token")
                self.assertEqual(len(users.docs), 1)
                hashed = users.docs[0]["password_hash"]
                self.assertTrue(ns["verify_password"](password, hashed))
                self.assertFalse(ns["verify_password"]("wrong", hashed))
                self.assertNotIn("password", users.docs[0])

    def test_existing_long_password_hashes_keep_legacy_verification(self):
        ns, _ = load_auth()
        password = "é" * 50
        hashed = bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()
        self.assertTrue(ns["verify_password"](password, hashed))
        self.assertFalse(ns["verify_password"]("wrong", hashed))
        self.assertFalse(ns["verify_password"](password, "invalid-hash"))

    def test_terms_gate_still_precedes_registration(self):
        ns, users = load_auth()
        with self.assertRaises(HTTPError) as caught:
            asyncio.run(ns["register"](SimpleNamespace(
                accepted_terms=False, password="a" * 73)))
        self.assertEqual(caught.exception.status_code, 400)
        self.assertIn("Terms", caught.exception.detail)
        self.assertEqual(users.lookups, 0)


if __name__ == "__main__":
    unittest.main()
