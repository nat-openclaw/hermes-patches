# Hermes Agent Patches

Community patches for [Hermes Agent](https://github.com/NousResearch/hermes-agent) by [Nous Research](https://nousresearch.com). These are local modifications that improve style consistency, platform behavior, and quality of life for specific use cases.

## What Are These Patches?

Hermes Agent supports local patches via `~/.hermes/local-patches/`. A cron job (`apply-local-hermes-patches`) runs every 30 minutes and applies any `.patch` files found there, ensuring modifications persist across updates.

This repository contains a curated collection of patches for:
- **Style reinforcement** — maintaining persona consistency after context compression
- **Photon/iMessage improvements** — better tapback handling, reactions, and message delivery
- **Telegram enhancements** — multiline message splitting
- **Gateway reliability** — faster reconnection on connection drops

## Patches

### Style & Compression

| Patch | Description |
|-------|-------------|
| `0001-fix-reinforce-SOUL.md-style-rules-after-compression.patch` | Reinjects SOUL.md style rules after context compression to prevent style drift |
| `0002-fix-photon-silent-final-sentinel.patch` | Fixes the `[[HERMES_SILENT_FINAL]]` sentinel handling for Photon responses |

### Photon/iMessage Platform

| Patch | Description |
|-------|-------------|
| `photon-adapter-richlink-reactions-replies.patch` | Adds rich link, reaction, and reply support to the Photon adapter |
| `photon-chunked-imessage.patch` | Implements chunked iMessage delivery for long responses |
| `photon-emoji-to-reaction.patch` | Converts single-emoji messages to tapback reactions |
| `photon-imessage-no-thinking-leak.patch` | Prevents thinking/reasoning output from leaking into iMessage |
| `photon-interrupt-tapback.patch` | Enables tapback reactions during message interruption |
| `photon-outbound-emoji-tapback.patch` | Handles outbound emoji as tapback reactions |
| `photon-sidecar-fast-reconnect.patch` | Reduces gRPC reconnection backoff from 30s max to 5s max |
| `photon-sidecar-richlink-reactions-replies.patch` | Adds rich link, reaction, and reply support to the sidecar |

### Telegram

| Patch | Description |
|-------|-------------|
| `telegram-split-multiline-replies.patch` | Splits multiline messages into separate bubbles |

### Gateway

| Patch | Description |
|-------|-------------|
| `gateway-reaction-only-silent-final.patch` | Handles reaction-only responses with silent final sentinel |

## Installation

```bash
# Clone this repo
git clone https://github.com/nat-openclaw/hermes-patches.git

# Copy patches to Hermes local patches directory
cp hermes-patches/*.patch ~/.hermes/local-patches/

# Patches are applied automatically every 30 minutes by the cron job
# Or apply manually:
python3 ~/.hermes/scripts/apply-local-hermes-patches.py
```

## Compatibility

- **Hermes Agent version**: Tested on v2.x (as of June 2026)
- **Patches may need rebasing** when Hermes updates modify the same files
- **Backup original files** before applying: patches create `.bak` files automatically

## Contributing

1. Test your patch against the latest Hermes Agent
2. Use the standard patch format (unified diff or V4A)
3. Include a descriptive filename: `<platform>-<feature>.patch`
4. Update this README with documentation

## License

These patches are provided as-is for the Hermes Agent community. See [Hermes Agent](https://github.com/NousResearch/hermes-agent) for the main project license.
