import os

# Unit tests never connect; these only satisfy settings validation outside Compose.
os.environ.setdefault("POSTGRES_PASSWORD", "test-only")
os.environ.setdefault("REDIS_PASSWORD", "test-only")
os.environ.setdefault("MINIO_ACCESS_KEY", "test-only")
os.environ.setdefault("MINIO_SECRET_KEY", "test-only")
os.environ.setdefault("JWT_SECRET", "test-only-secret-that-is-long-enough-123")
os.environ.setdefault("ENCRYPTION_KEY", "test-only-encryption-key-long-enough-1")
