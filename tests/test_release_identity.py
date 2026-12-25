"""Dependency constraints must participate in release identity."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("release_identity", Path(__file__).resolve().parents[1] / "backend/release_identity.py")
identity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(identity)

class ReleaseIdentityTests(unittest.TestCase):
    def test_constraints_change_identity_but_private_data_does_not(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "server.py").write_text("app = None\n")
            (root / "requirements.txt").write_text("-c constraints.txt\nfastapi>=0.110.1\n")
            constraints = root / "constraints.txt"
            constraints.write_text("fastapi==0.110.1\n")
            initial = identity.backend_source_fingerprint(root)
            (root / ".env").write_text("SECRET=synthetic\n")
            (root / "tests").mkdir()
            (root / "tests/test_fixture.py").write_text("synthetic = True\n")
            self.assertEqual(initial, identity.backend_source_fingerprint(root))
            constraints.write_text("fastapi==0.110.2\n")
            self.assertNotEqual(initial, identity.backend_source_fingerprint(root))
            constraints.unlink()
            with self.assertRaises(FileNotFoundError):
                identity.backend_source_fingerprint(root)

if __name__ == "__main__":
    unittest.main()
