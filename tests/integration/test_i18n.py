"""End-to-end i18n tests: interaction locales, guild_locale, Translator, and validation."""

from __future__ import annotations

from typing import ClassVar

import discord
import pytest
from discord import app_commands
from discord.ext import commands

import simcord


class _DemoTranslator(app_commands.Translator):
    _TABLE: ClassVar[dict[tuple[str, discord.Locale], str]] = {
        ("greet", discord.Locale.german): "gruessen",
        ("greet", discord.Locale.japanese): "挨拶",
        ("Greet a user", discord.Locale.german): "Einen Nutzer begrüßen",
        ("Greet a user", discord.Locale.japanese): "ユーザーに挨拶する",
        ("style", discord.Locale.german): "stil",
        ("Greeting style", discord.Locale.german): "Begrüßungsstil",
        ("casual", discord.Locale.japanese): "カジュアル",
        ("greeting", discord.Locale.german): "Hallo",
        ("greeting", discord.Locale.japanese): "こんにちは",
        ("greeting", discord.Locale.french): "Bonjour",
        ("greeting", discord.Locale.american_english): "Hello",
    }

    async def translate(
        self,
        string: app_commands.locale_str,
        locale: discord.Locale,
        context: app_commands.TranslationContextTypes,
    ) -> str | None:
        del context
        return self._TABLE.get((string.message, locale))


def _make_bot() -> commands.Bot:
    return commands.Bot(command_prefix="!", intents=discord.Intents.default())


async def test_interaction_locales_across_all_interaction_types() -> None:
    """User locale and guild preferred_locale flow through slash, autocomplete, context menu, components, modals, and DMs."""
    bot = _make_bot()
    observed: list[tuple[str, discord.Locale, discord.Locale | None]] = []

    class _LocaleModal(discord.ui.Modal, title="Note"):
        note = discord.ui.TextInput(label="Note", custom_id="note")

        async def on_submit(self, interaction: discord.Interaction) -> None:
            observed.append(("modal", interaction.locale, interaction.guild_locale))
            await interaction.response.send_message(f"modal:{interaction.locale.value}", ephemeral=True)

    class _LocaleView(discord.ui.View):
        @discord.ui.button(label="Open Modal", custom_id="open_modal")
        async def open_modal(
            self, interaction: discord.Interaction, _btn: discord.ui.Button[_LocaleView]
        ) -> None:
            observed.append(("button", interaction.locale, interaction.guild_locale))
            await interaction.response.send_modal(_LocaleModal())

        @discord.ui.select(
            custom_id="pick_one",
            options=[discord.SelectOption(label="Alpha", value="a")],
        )
        async def pick_one(
            self, interaction: discord.Interaction, _sel: discord.ui.Select[_LocaleView]
        ) -> None:
            observed.append(("select", interaction.locale, interaction.guild_locale))
            await interaction.response.send_message(f"select:{interaction.locale.value}", ephemeral=True)

    @bot.tree.command(name="probe", description="Inspect locales")
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    async def probe(interaction: discord.Interaction, term: str = "x") -> None:
        observed.append(("slash", interaction.locale, interaction.guild_locale))
        guild_loc = interaction.guild_locale.value if interaction.guild_locale else "none"
        await interaction.response.send_message(
            f"slash:{interaction.locale.value}:{guild_loc}:{term}",
            view=_LocaleView(),
        )

    @probe.autocomplete("term")
    async def probe_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
        observed.append(("autocomplete", interaction.locale, interaction.guild_locale))
        return [app_commands.Choice(name=f"{interaction.locale.value}:{current}", value="ok")]

    @bot.tree.context_menu(name="Inspect User")
    async def inspect_user(interaction: discord.Interaction, member: discord.Member) -> None:
        observed.append(("user_ctx", interaction.locale, interaction.guild_locale))
        await interaction.response.send_message(f"user:{member.id}:{interaction.locale.value}")

    @bot.tree.context_menu(name="Inspect Msg")
    async def inspect_msg(interaction: discord.Interaction, message: discord.Message) -> None:
        observed.append(("msg_ctx", interaction.locale, interaction.guild_locale))
        await interaction.response.send_message(f"msg:{message.id}:{interaction.locale.value}")

    async with simcord.run(bot) as env:
        guild = env.create_guild("Tokyo", preferred_locale=discord.Locale.japanese)
        channel = guild.create_text_channel("general")
        alice_user = env.create_user("alice", locale="de")
        alice = guild.add_member(alice_user)
        assert alice_user.locale == "de"
        assert alice.locale == "de"
        assert guild.preferred_locale == "ja"

        await bot.tree.sync()

        # Autocomplete + slash + select + button + modal + context menus in guild.
        choices = await alice.autocomplete(channel, "probe", "term", "hello")
        assert choices[0]["name"] == "de:hello"

        slash_res = await alice.slash(channel, "probe", term="ok")
        assert slash_res.response is not None
        assert slash_res.response.content == "slash:de:ja:ok"

        await alice.select(slash_res.response, custom_id="pick_one", values=["a"])
        modal_prompt = await alice.click(slash_res.response, label="Open Modal")
        await alice.submit_modal(modal_prompt, {"note": "hi"})
        await alice.context_menu(channel, "Inspect User", alice)
        await alice.context_menu(channel, "Inspect Msg", slash_res.response)

        # DM interaction has user's locale and guild_locale=None.
        dm_res = await alice_user.slash("probe", term="dm")
        assert dm_res.response is not None
        assert dm_res.response.content == "slash:de:none:dm"
        await alice_user.select(dm_res.response, custom_id="pick_one", values=["a"])

        assert observed == [
            ("autocomplete", discord.Locale.german, discord.Locale.japanese),
            ("slash", discord.Locale.german, discord.Locale.japanese),
            ("select", discord.Locale.german, discord.Locale.japanese),
            ("button", discord.Locale.german, discord.Locale.japanese),
            ("modal", discord.Locale.german, discord.Locale.japanese),
            ("user_ctx", discord.Locale.german, discord.Locale.japanese),
            ("msg_ctx", discord.Locale.german, discord.Locale.japanese),
            ("slash", discord.Locale.german, None),
            ("select", discord.Locale.german, None),
        ]
        env.raise_errors()


async def test_live_locale_updates_and_guild_edit_preferred_locale() -> None:
    """Changing user locale or guild preferred_locale (via builder or Guild.edit) updates subsequent interactions."""
    bot = _make_bot()

    @bot.tree.command(name="where", description="Echo locales")
    async def where(interaction: discord.Interaction) -> None:
        gl = interaction.guild_locale.value if interaction.guild_locale else "none"
        await interaction.response.send_message(f"{interaction.locale.value}/{gl}")

    async with simcord.run(bot) as env:
        guild = env.create_guild("Paris", preferred_locale="fr")
        channel = guild.create_text_channel("chat")
        bob = guild.add_member(env.create_user("bob", locale=discord.Locale.french))
        await bot.tree.sync()

        r1 = await bob.slash(channel, "where")
        assert r1.response is not None and r1.response.content == "fr/fr"

        # Switch user client language and guild preferred_locale via builder.
        bob.set_locale(discord.Locale.brazil_portuguese)
        guild.set_preferred_locale("es-ES")
        await env.settle()
        cached_guild = bot.get_guild(guild.id)
        assert cached_guild is not None
        assert cached_guild.preferred_locale == discord.Locale.spain_spanish

        r2 = await bob.slash(channel, "where")
        assert r2.response is not None and r2.response.content == "pt-BR/es-ES"

        # Bot edits guild preferred_locale via REST PATCH /guilds/{id}.
        await cached_guild.edit(preferred_locale=discord.Locale.korean)
        await env.settle()
        assert guild.preferred_locale == "ko"

        r3 = await bob.slash(channel, "where")
        assert r3.response is not None and r3.response.content == "pt-BR/ko"
        env.raise_errors()


async def test_app_commands_translator_sync_and_interaction_translate() -> None:
    """discord.app_commands.Translator localizations round-trip through sync() and interaction.translate()."""
    bot = _make_bot()

    @bot.tree.command(
        name=app_commands.locale_str("greet"),
        description=app_commands.locale_str("Greet a user"),
    )
    @app_commands.describe(style=app_commands.locale_str("Greeting style"))
    @app_commands.rename(style=app_commands.locale_str("style"))
    @app_commands.choices(
        style=[app_commands.Choice(name=app_commands.locale_str("casual"), value="casual")],
    )
    async def greet(interaction: discord.Interaction, style: app_commands.Choice[str]) -> None:
        word = await interaction.translate(app_commands.locale_str("greeting"))
        await interaction.response.send_message(f"{word} ({style.value})")

    async with simcord.run(bot) as env:
        await bot.tree.set_translator(_DemoTranslator())
        guild = env.create_guild("Global")
        channel = guild.create_text_channel("general")
        user = guild.add_member(env.create_user("yumi", locale="ja"))

        synced = await bot.tree.sync()
        assert len(synced) == 1
        cmd = synced[0]
        assert cmd.name == "greet"
        assert cmd.name_localizations == {
            discord.Locale.german: "gruessen",
            discord.Locale.japanese: "挨拶",
        }
        assert cmd.description_localizations == {
            discord.Locale.german: "Einen Nutzer begrüßen",
            discord.Locale.japanese: "ユーザーに挨拶する",
        }
        opt = cmd.options[0]
        assert opt.name_localizations == {discord.Locale.german: "stil"}
        assert opt.description_localizations == {discord.Locale.german: "Begrüßungsstil"}
        assert opt.choices[0].name_localizations == {discord.Locale.japanese: "カジュアル"}

        # interaction.translate() dynamically follows user's interaction.locale.
        r_ja = await user.slash(channel, "greet", style="casual")
        assert r_ja.response is not None and r_ja.response.content == "こんにちは (casual)"

        user.set_locale("de")
        r_de = await user.slash(channel, "greet", style="casual")
        assert r_de.response is not None and r_de.response.content == "Hallo (casual)"

        user.set_locale(discord.Locale.french)
        r_fr = await user.slash(channel, "greet", style="casual")
        assert r_fr.response is not None and r_fr.response.content == "Bonjour (casual)"
        env.raise_errors()


async def test_locales_persist_across_restart_and_validate_inputs() -> None:
    """User and guild locales survive env.restart_bot(); invalid locales fail loudly with SetupError."""
    bot = _make_bot()

    @bot.tree.command(name="lang", description="Return locales")
    async def lang(interaction: discord.Interaction) -> None:
        gl = interaction.guild_locale.value if interaction.guild_locale else "none"
        await interaction.response.send_message(f"{interaction.locale.value}:{gl}")

    async with simcord.run(bot) as env:
        with pytest.raises(simcord.SetupError, match="unsupported locale"):
            env.create_user("bad", locale="xx-INVALID")
        with pytest.raises(simcord.SetupError, match="unsupported locale"):
            env.create_guild("Bad Guild", preferred_locale="zz-NOPE")

        guild = env.create_guild("Berlin", preferred_locale="de")
        channel = guild.create_text_channel("chat")
        user_handle = env.create_user("hans", locale="en-GB")
        hans = guild.add_member(user_handle)

        with pytest.raises(simcord.SetupError, match="unsupported locale"):
            hans.set_locale("not-a-locale")
        with pytest.raises(simcord.SetupError, match="unsupported locale"):
            guild.set_preferred_locale("not-a-locale")

        await bot.tree.sync()

        new_bot = _make_bot()

        @new_bot.tree.command(name="lang", description="Return locales")
        async def lang2(interaction: discord.Interaction) -> None:
            gl = interaction.guild_locale.value if interaction.guild_locale else "none"
            await interaction.response.send_message(f"{interaction.locale.value}:{gl}")

        await env.restart_bot(new_bot)
        await new_bot.tree.sync()

        res = await hans.slash(channel, "lang")
        assert res.response is not None and res.response.content == "en-GB:de"
        env.raise_errors()
