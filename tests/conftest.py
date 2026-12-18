import asyncio

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


@pytest.fixture(scope="session")
def rsa_keys() -> tuple[str, str]:
    """A throwaway key pair, standing in for the app's real .pem file."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public_pem = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return private_pem, public_pem


@pytest.fixture
def app_env(tmp_path, monkeypatch, rsa_keys):
    from reviewly.config import get_settings

    key_file = tmp_path / "app.pem"
    key_file.write_text(rsa_keys[0])
    monkeypatch.setenv("GITHUB_APP_ID", "12345")
    monkeypatch.setenv("GITHUB_PRIVATE_KEY_PATH", str(key_file))
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-secret")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def redis():
    """An in-memory Redis (fakeredis) with arq's queue methods, standing in for the real one."""
    from arq.connections import ArqRedis
    from fakeredis import FakeAsyncRedis

    return ArqRedis(connection_pool=FakeAsyncRedis().connection_pool)


@pytest.fixture
def engine(tmp_path):
    """A fresh SQLite database with Reviewly's tables, standing in for Postgres."""
    from reviewly import db

    engine = asyncio.run(db.connect(f"sqlite+aiosqlite:///{tmp_path / 'reviewly.db'}"))
    yield engine
    asyncio.run(engine.dispose())
