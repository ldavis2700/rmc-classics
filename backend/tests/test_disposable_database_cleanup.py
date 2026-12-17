"""No network: enforce cleanup ownership and scope after app-client shutdown."""
import pytest
from pymongo import MongoClient
from pymongo.errors import InvalidOperation
import test_account_deletion_mongo_http as fixture_module

URI = 'mongodb://127.0.0.1:27017/?serverSelectionTimeoutMS=5000'
NAME = 'rmc_deletion_test_' + 'a' * 32


def test_cleanup_uses_own_connection_after_app_client_is_closed(monkeypatch):
    app_client = MongoClient(URI, connect=False)
    app_client.close()
    with pytest.raises(InvalidOperation, match='after close'):
        app_client.drop_database(NAME)
    calls = []
    class Cleanup:
        def __enter__(self): return self
        def drop_database(self, name): calls.append(('drop', name))
        def __exit__(self, *error): calls.append(('close', error[0]))
    def connect(uri, **options):
        calls.append(('connect', uri, options))
        return Cleanup()
    monkeypatch.setattr(fixture_module, 'MongoClient', connect)
    fixture_module.drop_disposable_database(URI, NAME)
    assert calls == [('connect', URI, {'serverSelectionTimeoutMS': 5000}),
                     ('drop', NAME), ('close', None)]


@pytest.mark.parametrize('uri,name', [
    ('mongodb://remote.example:27017', NAME),
    (URI, 'production'), (URI, 'rmc_deletion_test_'),
    (URI, NAME + 'extra'), (URI, None),
])
def test_invalid_scope_never_opens_cleanup_connection(monkeypatch, uri, name):
    def forbidden(*args, **kwargs): raise AssertionError('Must not connect')
    monkeypatch.setattr(fixture_module, 'MongoClient', forbidden)
    with pytest.raises(RuntimeError): fixture_module.drop_disposable_database(uri, name)


def test_cleanup_failure_surfaces_and_closes_connection(monkeypatch):
    closed = []
    class Cleanup:
        def __enter__(self): return self
        def drop_database(self, name): raise RuntimeError('cleanup interrupted')
        def __exit__(self, *error): closed.append(error[0])
    monkeypatch.setattr(fixture_module, 'MongoClient', lambda *a, **k: Cleanup())
    with pytest.raises(RuntimeError, match='cleanup interrupted'):
        fixture_module.drop_disposable_database(URI, NAME)
    assert closed == [RuntimeError]
