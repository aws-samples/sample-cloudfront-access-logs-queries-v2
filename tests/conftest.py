# tests/conftest.py
import os
import pytest

@pytest.fixture(autouse=True)
def aws_credentials():
    """Mocked AWS Credentials for moto."""
    # nosec B105 - These are mock credentials for testing, not real secrets
    os.environ['AWS_ACCESS_KEY_ID'] = 'testing'  # nosec B105
    os.environ['AWS_SECRET_ACCESS_KEY'] = 'testing'  # nosec B105
    os.environ['AWS_SECURITY_TOKEN'] = 'testing'  # nosec B105
    os.environ['AWS_SESSION_TOKEN'] = 'testing'  # nosec B105
    os.environ['AWS_DEFAULT_REGION'] = 'us-east-1'
