# --8<-- [start:ping]
async def test_ping(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    await alice.send(channel, "!ping")

    assert channel.last_message.content == "Pong!"


# --8<-- [end:ping]
# --8<-- [start:slash]
async def test_hello(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))

    result = await alice.slash(channel, "hello", name="Bob")

    assert result.response.content == "Hello, Bob!"


# --8<-- [end:slash]
# --8<-- [start:button]
async def test_wave_button(simcord_env):
    guild = simcord_env.create_guild()
    channel = guild.create_text_channel("general")
    alice = guild.add_member(simcord_env.create_user("alice"))
    bob = guild.add_member(simcord_env.create_user("bob"))

    greeting = await alice.slash(channel, "hello", name="Bob")
    clicked = await bob.click(greeting.response.message, label="Wave back")

    assert clicked.response.content == "bob waves back!"


# --8<-- [end:button]
