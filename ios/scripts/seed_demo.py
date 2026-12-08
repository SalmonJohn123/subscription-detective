"""Populate an explicitly local demo account; never connects to a remote server."""
from datetime import date, timedelta
import httpx

USERNAME = 'detectivedemo'
PASSWORD = 'LocalDemo2026'
with httpx.Client(base_url='http://127.0.0.1:8000', timeout=30) as client:
    credentials = {'username': USERNAME, 'password': PASSWORD}
    response = client.post('/api/auth/register', json=credentials)
    if response.status_code == 409:
        response = client.post('/api/auth/login', json=credentials)
    response.raise_for_status()
    existing = {item['name'].lower() for item in client.get('/api/subscriptions').json()}
    samples = [
        ('Netflix', '15.49', 'monthly', 'Entertainment', 2),
        ('Spotify', '11.99', 'monthly', 'Music', 4),
        ('iCloud+', '2.99', 'monthly', 'Software', 6),
        ('Notion', '10.00', 'monthly', 'Software', 10),
        ('Adobe Photography', '119.88', 'yearly', 'Software', 18),
        ('Fitness Club', '29.00', 'monthly', 'Health', 12),
    ]
    for name, cost, cycle, category, days in samples:
        if name.lower() not in existing:
            response = client.post('/api/subscriptions', json={
                'name': name, 'cost': cost, 'billing_cycle': cycle, 'category': category,
                'next_payment': (date.today() + timedelta(days=days)).isoformat(),
                'notes': 'Fictional sample plan for local UI review.',
            })
            response.raise_for_status()
    client.put('/api/budget', json={'monthly_budget': '120.00'}).raise_for_status()
print(f'Local demo ready. Username: {USERNAME}  Password: {PASSWORD}')
