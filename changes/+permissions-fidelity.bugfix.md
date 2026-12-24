REST requests now need the permissions Discord asks for. If a test fails with `Forbidden`, find its area here and grant the bot what is listed:

- Bans: reading them needs `ban_members` or `view_audit_log`.
- Prunes: estimating and running one both need `manage_guild` and `kick_members`.
- Invites: listing a server's invites needs `manage_guild` or `view_audit_log`, and leaves out usage details without `manage_guild`. Deleting one needs `manage_channels` or `manage_guild`.
- Emojis and stickers: creating one needs `create_expressions`. That is also enough to edit or delete the bot's own; others need `manage_expressions`.
- Members: listing them needs the `members` intent to be approved.
- Voice: fetching another member's voice state needs `connect`. Suppressing someone needs a stage channel.
- Stages: starting, editing or ending one needs `manage_channels`, `mute_members` and `move_members`. A second stage in the same channel fails with `150006` instead of `50035`.
- Scheduled events: creating one needs `create_events`, plus `connect` in a voice channel or the stage permissions in a stage. That is also enough to change the bot's own; others need `manage_events`. Events in channels the bot cannot see are hidden.
- AutoMod: a rule with a timeout action needs `moderate_members`. New rules are off unless created with `enabled=True`.
- Another application's ID raises `RouteNotImplemented`, or `NotFound` (`10002`) for monetization and server command permissions.
