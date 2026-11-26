from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models import Base, Pitch, User, UserRole


@pytest.fixture
def dekka_client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = factory()
    customer = User(email="dekka-customer@example.com", phone="+201122233344", full_name="Dekka Customer",
                    password_hash=hash_password("customer-password"), role=UserRole.customer)
    admin = User(email="dekka-admin@example.com", phone="+201122233355", full_name="Dekka Admin",
                 password_hash=hash_password("admin-password"), role=UserRole.admin)
    pitch = Pitch(slug="pitch_5", name="Pitch 5-a-side", size=5, price_per_hour=Decimal("510.00"),
                  opening_time="08:00", closing_time="23:00", timezone="Africa/Cairo")
    db.add_all([customer, admin, pitch])
    db.commit()
    customer_id, admin_id, pitch_id = customer.id, admin.id, pitch.id
    db.close()

    def override_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    client = TestClient(app)
    client.customer_headers = {"Authorization": f"Bearer {create_access_token(customer_id, 'customer')}"}
    client.admin_headers = {"Authorization": f"Bearer {create_access_token(admin_id, 'admin')}"}
    client.pitch_id = pitch_id
    yield client
    app.dependency_overrides.pop(get_db, None)
    client.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def future_window():
    local = (datetime.now(timezone.utc) + timedelta(days=3)).astimezone(timezone(timedelta(hours=2)))
    start = local.replace(hour=12, minute=0, second=0, microsecond=0)
    return start, start + timedelta(hours=1)


def test_pitch_booking_prices_idempotency_and_conflict_envelope(dekka_client):
    start, end = future_window()
    payload = {"pitch_id": "pitch_5", "starts_at": start.isoformat(), "ends_at": end.isoformat()}
    response = dekka_client.post("/api/v1/bookings", headers={**dekka_client.customer_headers, "Idempotency-Key": "test-key"}, json=payload)
    assert response.status_code == 201
    body = response.json()
    assert body["amount"] == 510
    assert body["pitch_slug"] == "pitch_5"
    assert body["pitch_name"] == "Pitch 5-a-side"
    replay = dekka_client.post("/api/v1/bookings", headers={**dekka_client.customer_headers, "Idempotency-Key": "test-key"}, json=payload)
    assert replay.status_code == 201
    assert replay.json()["id"] == response.json()["id"]
    conflict = dekka_client.post("/api/v1/bookings", headers={**dekka_client.customer_headers, "Idempotency-Key": "test-key"}, json={**payload, "ends_at": (end + timedelta(minutes=30)).isoformat()})
    assert conflict.status_code == 409
    assert set(conflict.json()) == {"code", "message_key", "details"}


def test_default_pitch_seed_names_and_validation_error_envelope(dekka_client):
    response = dekka_client.get("/api/v1/pitches")
    assert response.status_code == 200
    assert [row["slug"] for row in response.json()] == ["pitch_5"]
    assert response.json()[0]["image_url"] is None
    invalid = dekka_client.post("/api/v1/bookings", headers=dekka_client.customer_headers, json={})
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "VALIDATION_ERROR"
    assert invalid.json()["message_key"] == "validation_error"


def admin_pitch_payload(**overrides):
    payload = {
        "name": "Practice Pitch",
        "slug": "practice-pitch",
        "size": 5,
        "price_per_hour": 600,
        "opening_time": "08:00",
        "closing_time": "23:00",
    }
    payload.update(overrides)
    return payload


def test_admin_pitch_access_requires_admin_role(dekka_client):
    anonymous = dekka_client.get("/api/v1/admin/pitches")
    assert anonymous.status_code == 401

    player = dekka_client.get("/api/v1/admin/pitches", headers=dekka_client.customer_headers)
    assert player.status_code == 403
    assert player.json()["message_key"] == "forbidden"


def test_admin_pitch_validation_uses_specific_message_keys(dekka_client):
    headers = dekka_client.admin_headers
    cases = [
        ({"size": 6}, "pitch_size_invalid"),
        ({"price_per_hour": 0}, "pitch_price_invalid"),
        ({"opening_time": "23:00", "closing_time": "08:00"}, "pitch_hours_invalid"),
        ({"image_url": "https://images.example.com/pitch.jpg"}, "pitch_image_url_invalid"),
    ]
    for index, (changes, message_key) in enumerate(cases):
        response = dekka_client.post(
            "/api/v1/admin/pitches",
            headers=headers,
            json=admin_pitch_payload(slug=f"invalid-pitch-{index}", **changes),
        )
        assert response.status_code == 422
        assert response.json()["code"] == "HTTP_422"
        assert response.json()["message_key"] == message_key


def test_admin_pitch_slug_must_be_unique(dekka_client):
    response = dekka_client.post(
        "/api/v1/admin/pitches",
        headers=dekka_client.admin_headers,
        json=admin_pitch_payload(slug="pitch_5"),
    )
    assert response.status_code == 409
    assert response.json()["message_key"] == "pitch_slug_taken"


def test_admin_pitch_create_generates_slug_and_returns_image_url(dekka_client):
    response = dekka_client.post(
        "/api/v1/admin/pitches",
        headers=dekka_client.admin_headers,
        json=admin_pitch_payload(name="Practice Pitch", slug=None, image_url="/media/pitch-photo.webp"),
    )
    assert response.status_code == 201
    body = response.json()
    assert body["slug"] == "practice-pitch"
    assert body["image_url"] == "/media/pitch-photo.webp"
    assert body["upcoming_bookings_count"] == 0


def test_admin_pitch_deactivation_hides_pitch_and_preserves_booking_amount(dekka_client):
    starts, ends = future_window()
    booking_response = dekka_client.post(
        "/api/v1/bookings",
        headers=dekka_client.customer_headers,
        json={"pitch_id": "pitch_5", "starts_at": starts.isoformat(), "ends_at": ends.isoformat()},
    )
    assert booking_response.status_code == 201
    original_amount = booking_response.json()["amount"]

    price_update = dekka_client.patch(
        f"/api/v1/admin/pitches/{dekka_client.pitch_id}",
        headers=dekka_client.admin_headers,
        json={"price_per_hour": 999},
    )
    assert price_update.status_code == 200
    booking_after_price_change = dekka_client.get(
        f"/api/v1/bookings/{booking_response.json()['id']}",
        headers=dekka_client.customer_headers,
    )
    assert booking_after_price_change.json()["amount"] == original_amount

    deactivated = dekka_client.patch(
        f"/api/v1/admin/pitches/{dekka_client.pitch_id}",
        headers=dekka_client.admin_headers,
        json={"is_active": False},
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["is_active"] is False
    assert deactivated.json()["upcoming_bookings_count"] == 1
    booking_after_deactivation = dekka_client.get(
        f"/api/v1/bookings/{booking_response.json()['id']}",
        headers=dekka_client.customer_headers,
    )
    assert booking_after_deactivation.status_code == 200
    assert booking_after_deactivation.json()["amount"] == original_amount

    admin_list = dekka_client.get("/api/v1/admin/pitches", headers=dekka_client.admin_headers)
    assert any(pitch["id"] == dekka_client.pitch_id and not pitch["is_active"] for pitch in admin_list.json())
    public_list = dekka_client.get("/api/v1/pitches")
    assert all(pitch["id"] != dekka_client.pitch_id for pitch in public_list.json())
    availability = dekka_client.get(
        f"/api/v1/pitches/{dekka_client.pitch_id}/availability",
        params={"day": starts.date().isoformat()},
    )
    assert availability.status_code == 404
    new_booking = dekka_client.post(
        "/api/v1/bookings",
        headers=dekka_client.customer_headers,
        json={"pitch_id": "pitch_5", "starts_at": (starts + timedelta(days=1)).isoformat(),
              "ends_at": (ends + timedelta(days=1)).isoformat()},
    )
    assert new_booking.status_code == 404
    assert new_booking.json()["message_key"] == "pitch_not_found"
    new_match = dekka_client.post(
        "/api/v1/matches",
        headers=dekka_client.customer_headers,
        json={
            "pitch_id": "pitch_5",
            "starts_at": (starts + timedelta(days=2)).isoformat(),
            "duration_minutes": 60,
            "max_players": 5,
        },
    )
    assert new_match.status_code == 404
    assert new_match.json()["message_key"] == "pitch_not_found"


def test_admin_pitch_update_requires_valid_hours_and_accepts_upload_url(dekka_client):
    response = dekka_client.patch(
        f"/api/v1/admin/pitches/{dekka_client.pitch_id}",
        headers=dekka_client.admin_headers,
        json={"opening_time": "23:00"},
    )
    assert response.status_code == 422
    assert response.json()["message_key"] == "pitch_hours_invalid"

    response = dekka_client.patch(
        f"/api/v1/admin/pitches/{dekka_client.pitch_id}",
        headers=dekka_client.admin_headers,
        json={"image_url": "http://testserver/media/pitch.webp"},
    )
    assert response.status_code == 200
    assert response.json()["image_url"] == "http://testserver/media/pitch.webp"


def test_admin_pitch_patch_reports_missing_pitch(dekka_client):
    response = dekka_client.patch(
        "/api/v1/admin/pitches/missing-pitch",
        headers=dekka_client.admin_headers,
        json={"is_active": False},
    )
    assert response.status_code == 404
    assert response.json()["message_key"] == "pitch_not_found"


def test_match_and_chat_include_display_names(dekka_client):
    starts, _ends = future_window()
    created = dekka_client.post(
        "/api/v1/matches",
        headers=dekka_client.customer_headers,
        json={
            "pitch_id": "pitch_5",
            "starts_at": starts.isoformat(),
            "duration_minutes": 60,
            "max_players": 5,
            "description": "Evening game",
        },
    )
    assert created.status_code == 201
    match = created.json()
    assert match["pitch_name"] == "Pitch 5-a-side"
    assert match["host_name"] == "Dekka Customer"
    assert match["player_count"] == 1

    listed = dekka_client.get("/api/v1/matches", params={"status": "open"})
    assert listed.status_code == 200
    row = next(item for item in listed.json() if item["id"] == match["id"])
    assert row["player_count"] == 1
    assert row["pitch_slug"] == "pitch_5"

    posted = dekka_client.post(
        f"/api/v1/matches/{match['id']}/chat",
        headers=dekka_client.customer_headers,
        json={"body": "See you there"},
    )
    assert posted.status_code == 201
    assert posted.json()["sender_name"] == "Dekka Customer"
    messages = dekka_client.get(f"/api/v1/matches/{match['id']}/chat", headers=dekka_client.customer_headers)
    assert messages.status_code == 200
    assert messages.json()[0]["sender_name"] == "Dekka Customer"
    assert messages.json()[0]["body"] == "See you there"
