from conftest import api_register


def test_native_cancel_link_uses_existing_service_directory(alice):
    sub = alice.post('/api/subscriptions', json={
        'name': 'Netflix', 'cost': '15.49', 'billing_cycle': 'monthly',
        'next_payment': '2026-12-15',
    }).json()
    response = alice.get(f"/api/subscriptions/{sub['id']}/cancel-link")
    assert response.status_code == 200
    assert response.json() == {'url': 'https://www.netflix.com/cancelplan', 'official': True}
    assert alice.get('/api/subscriptions').json() == [sub]


def test_native_cancel_link_requires_ownership(alice, make_client):
    sub = alice.post('/api/subscriptions', json={
        'name': 'Netflix', 'cost': '15.49', 'billing_cycle': 'monthly',
        'next_payment': '2026-12-15',
    }).json()
    other = make_client()
    path = f"/api/subscriptions/{sub['id']}/cancel-link"
    assert other.get(path).status_code == 401
    api_register(other, 'bob')
    assert other.get(path).status_code == 404
