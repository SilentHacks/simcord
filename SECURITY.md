# Security

SimCord makes no network connections to Discord and needs no token. Its fake login accepts
any string, so never put a real token in your tests. [Preview](https://simcord.readthedocs.io/en/latest/guides/preview/#use-preview-on-a-remote-machine)
serves a page on `127.0.0.1` only, and its URL contains a secret: don't share or log it.

To report a security issue, use a private
[GitHub security advisory](https://github.com/SilentHacks/simcord/security/advisories/new),
not a public issue.
