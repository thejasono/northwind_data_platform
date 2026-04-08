from schema.data_governance import apply_payload_policies


def test_apply_payload_policies_masks_and_hashes_customer_email() -> None:
    payload = {
        "customer_id": 1,
        "email": "Alice@example.com",
    }

    transformed = apply_payload_policies("app.customers", payload)

    assert transformed["email"] == "a***@example.com"
    assert transformed["email_masked"] == "a***@example.com"
    assert len(transformed["email_sha256"]) == 64


def test_apply_payload_policies_non_sensitive_table_is_unchanged() -> None:
    payload = {"order_id": 99, "status": "PAID"}

    transformed = apply_payload_policies("app.orders", payload)

    assert transformed == payload
