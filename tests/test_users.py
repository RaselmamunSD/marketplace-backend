from httpx import AsyncClient

from tests.conftest import register_and_get_headers


async def test_profile_preferences_consents_follow_and_delete(client: AsyncClient) -> None:
    h1, u1 = await register_and_get_headers(
        client, full_name="Seller One", email="s1@example.com", phone="01711111111"
    )
    h2, u2 = await register_and_get_headers(
        client, full_name="Buyer Two", email="b2@example.com", phone="01722222222"
    )

    patch = await client.patch(
        "/api/v1/users/me",
        headers=h1,
        json={"bio": "Trusted electronics seller in Dhaka", "preferred_lang": "en"},
    )
    assert patch.status_code == 200
    assert patch.json()["data"]["bio"] == "Trusted electronics seller in Dhaka"

    prefs = await client.patch(
        "/api/v1/users/me/preferences",
        headers=h1,
        json={"notification_prefs": {"sms": True}},
    )
    assert prefs.status_code == 200
    assert prefs.json()["data"]["notification_prefs"]["sms"] is True

    consents = await client.put(
        "/api/v1/users/me/consents",
        headers=h1,
        json={"consents": [{"consent_type": "analytics_pixels", "granted": True}]},
    )
    assert consents.status_code == 200
    assert consents.json()["data"][0]["granted"] is True

    # Follow seller
    self_follow = await client.post(f"/api/v1/users/{u1['user']['id']}/follow", headers=h1)
    assert self_follow.status_code == 409

    follow = await client.post(f"/api/v1/users/{u1['user']['id']}/follow", headers=h2)
    assert follow.status_code == 200

    pub = await client.get(f"/api/v1/users/{u1['user']['id']}/public")
    assert pub.status_code == 200
    pub_data = pub.json()["data"]
    assert pub_data["followers_count"] == 1
    assert "email" not in pub_data
    assert "phone" not in pub_data

    # Delete account anonymizes PII and revokes tokens
    deleted = await client.delete("/api/v1/users/me", headers=h2)
    assert deleted.status_code == 200
    assert (await client.get("/api/v1/users/me", headers=h2)).status_code == 401
    assert (await client.get(f"/api/v1/users/{u2['user']['id']}/public")).status_code == 404
