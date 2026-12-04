"""Sample data for the mock members API."""

MEMBERS = {
    "12345": {"id": "12345", "name": "Ada Lovelace", "email": "ada@example.com", "balance": 1520.75, "status": "active"},
    "23456": {"id": "23456", "name": "Alan Turing", "email": "alan@example.com", "balance": 310.00, "status": "active"},
    "34567": {"id": "34567", "name": "Grace Hopper", "email": "grace@example.com", "balance": 0.0, "status": "suspended"},
    "45678": {"id": "45678", "name": "Katherine Johnson", "email": "katherine@example.com", "balance": 8890.10, "status": "active"},
}

ACCOUNTS = {
    "ACC-001": {"account_id": "ACC-001", "member_id": "12345", "balance": 1520.75, "currency": "USD"},
    "ACC-002": {"account_id": "ACC-002", "member_id": "23456", "balance": 310.00, "currency": "USD"},
    "ACC-003": {"account_id": "ACC-003", "member_id": "45678", "balance": 8890.10, "currency": "EUR"},
}
