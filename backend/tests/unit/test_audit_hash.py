import uuid
from datetime import UTC, datetime, timedelta, timezone

from app.services import audit

AT = datetime(2026, 12, 18, 10, 0, 0, 123456, tzinfo=UTC)
BASE = dict(at=AT, actor_id=uuid.UUID(int=1), actor_email="a@example.com", action="POST /projects",
            project_id=uuid.UUID(int=2), status=201, ip="10.0.0.1", detail={"params": "{}"})


def h(prev=audit.GENESIS, **changes):
    return audit.compute_hash(prev, **{**BASE, **changes})


def test_the_hash_is_stable_and_covers_every_field():
    assert h() == h() and len(h()) == 64
    variants = [
        dict(at=AT + timedelta(microseconds=1)), dict(actor_id=uuid.UUID(int=9)), dict(actor_email="b@example.com"),
        dict(action="DELETE /projects"), dict(project_id=None), dict(status=200), dict(ip="10.0.0.2"),
        dict(detail={"params": "x"}),
    ]
    assert len({h(), *(h(**v) for v in variants)}) == len(variants) + 1
    assert h(prev="1" * 64) != h()


def test_the_same_instant_in_another_time_zone_gives_the_same_hash():
    # The database may hand the time back in its own zone; the hash must not care.
    assert h(at=AT.astimezone(timezone(timedelta(hours=5, minutes=30)))) == h()


def test_detail_is_reduced_to_short_plain_values():
    clean = audit._clean_detail({"a": 1, "b": True, "c": None, "d": "x" * 500, "e": {"nested": "secret"}, "f" * 60: 1})
    assert clean["a"] == 1 and clean["b"] is True and clean["c"] is None
    assert len(clean["d"]) == 200 and isinstance(clean["e"], str)
    assert all(len(k) <= 40 for k in clean)
    assert audit._clean_detail({f"k{i}": "v" * 190 for i in range(30)}) == {"truncated": True}
    assert audit._clean_detail(None) == {}
