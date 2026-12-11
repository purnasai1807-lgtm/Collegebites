import pytest

from app.core.config import Settings


def _production_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "ENVIRONMENT": "production",
        "SECRET_KEY": "s" * 64,
        "QR_SIGNING_SECRET": "q" * 64,
        "CRON_SECRET": "c" * 32,
        "RAZORPAY_KEY_ID": "rzp_live_example",
        "RAZORPAY_KEY_SECRET": "gateway-secret",
        "RAZORPAY_WEBHOOK_SECRET": "webhook-secret",
        "RAZORPAY_TEST_MODE": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_validates_live_production_credentials():
    _production_settings().validate_production_secrets()


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"CRON_SECRET": "short"}, "CRON_SECRET"),
        ({"RAZORPAY_KEY_ID": "rzp_test_example"}, "live Razorpay key"),
        ({"RAZORPAY_KEY_SECRET": ""}, "RAZORPAY_KEY_SECRET"),
        ({"RAZORPAY_WEBHOOK_SECRET": ""}, "RAZORPAY_WEBHOOK_SECRET"),
        ({"RAZORPAY_TEST_MODE": True}, "RAZORPAY_TEST_MODE"),
    ],
)
def test_rejects_unsafe_production_configuration(override, message):
    with pytest.raises(RuntimeError, match=message):
        _production_settings(**override).validate_production_secrets()
