import pytest

from .test_fixtures import HOME_GUILD_ID, create_bot


@pytest.fixture
def simcord_bot():
    return create_bot(sync=False)  # a bot that never syncs its commands


# --8<-- [start:marker]
@pytest.mark.simcord(strict_sync=False)
async def test_without_sync(simcord_env):
    guild = simcord_env.create_guild(id=HOME_GUILD_ID)
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    result = await alice.slash(channel, "hello")
    assert result.response.content == "Hello!"


# --8<-- [end:marker]
