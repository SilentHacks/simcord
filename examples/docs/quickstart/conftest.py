import pytest
from mybot import create_bot


@pytest.fixture
def simcord_bot():
    return create_bot()
