# Hermes Agent Patches - Developer Guide

This guide explains how to create, apply, and manage local patches for Hermes Agent.

## Overview

Hermes Agent supports a local patch system that allows users to modify the agent's behavior without forking the main repository. Patches are stored in `~/.hermes/local-patches/` and applied automatically by a cron job.

## How Patches Work

### Patch Locations

- **Patches directory**: `~/.hermes/local-patches/`
- **Apply script**: `~/.hermes/scripts/apply-local-hermes-patches.py`
- **Cron job**: `reapply local hermes patches` (runs every 30 minutes)
- **Backup files**: Created as `*.bak` before patching

### Patch Formats

Hermes supports two patch formats:

1. **Unified diff** (standard git format):
```diff
diff --git a/path/to/file.py b/path/to/file.py
index abc1234..def5678 100644
--- a/path/to/file.py
+++ b/path/to/file.py
@@ -10,6 +10,7 @@
 existing context
+added line
 existing context
```

2. **V4A format** (simpler, used by the `patch` tool):
```
*** Begin Patch
*** Update File: path/to/file.py
@@ context hint @@
 context line
-removed line
+added line
*** End Patch
```

## Creating Patches

### Step 1: Make Your Changes

Edit the Hermes source code directly:

```bash
# Find the file you want to modify
find ~/.hermes/hermes-agent -name "*.py" | grep -i "filename"

# Edit the file
nano ~/.hermes/hermes-agent/path/to/file.py
```

### Step 2: Generate the Patch

**Option A: Using git (recommended)**
```bash
cd ~/.hermes/hermes-agent
git diff > ~/.hermes/local-patches/my-feature.patch
git checkout .  # Reset working directory
```

**Option B: Using the patch tool (for non-git workflows)**
```bash
# Create patch manually in V4A format
cat > ~/.hermes/local-patches/my-feature.patch << 'EOF'
*** Begin Patch
*** Update File: path/to/file.py
@@ old context @@
-old line
+new line
*** End Patch
EOF
```

### Step 3: Test Your Patch

```bash
# Apply manually
python3 ~/.hermes/scripts/apply-local-hermes-patches.py

# Or wait for the cron job (runs every 30 minutes)
```

### Step 4: Document Your Patch

Update the README.md with:
- Patch name and description
- What problem it solves
- Any compatibility notes

## Applying Patches

### Automatic (Recommended)

Patches are applied automatically by the cron job `reapply local hermes patches`. This runs every 30 minutes and:
1. Scans `~/.hermes/local-patches/` for `.patch` files
2. Creates backups of original files
3. Applies patches using the `patch` tool
4. Logs results to `~/.hermes/local-patches/last-failure.json` if any fail

### Manual Application

```bash
# Apply all patches
python3 ~/.hermes/scripts/apply-local-hermes-patches.py

# Apply a specific patch
cd ~/.hermes/hermes-agent
patch -p1 < ~/.hermes/local-patches/my-feature.patch
```

### Checking Patch Status

```bash
# View last patch application results
cat ~/.hermes/local-patches/last-failure.json

# Check if patches are applied
ls -la ~/.hermes/local-patches/*.bak
```

## Removing Patches

1. Delete the patch file:
```bash
rm ~/.hermes/local-patches/my-feature.patch
```

2. Restore from backup (if available):
```bash
cp ~/.hermes/hermes-agent/path/to/file.py.bak ~/.hermes/hermes-agent/path/to/file.py
```

3. Or restore from git:
```bash
cd ~/.hermes/hermes-agent
git checkout path/to/file.py
```

## Troubleshooting

### Patch Fails to Apply

**Cause**: The file has been modified by a Hermes update.

**Solution**:
1. Check the backup file: `file.py.bak`
2. Manually merge changes
3. Regenerate the patch

### Patches Not Applied Automatically

**Cause**: Cron job may not be running.

**Check**:
```bash
hermes cron list | grep "reapply local hermes patches"
```

**Fix**:
```bash
hermes cron resume <job_id>
```

### Changes Not Taking Effect

**Cause**: Gateway needs restart to pick up code changes.

**Fix**:
```bash
hermes gateway restart
```

## Version Compatibility

- **Hermes Agent**: v2.x (June 2026)
- **Node.js**: v22+ (for sidecar patches)
- **Python**: 3.11+

Patches may need rebasing when Hermes updates modify the same files. Always test after updates.

## Best Practices

1. **Keep patches focused**: One feature/fix per patch
2. **Use descriptive names**: `<platform>-<feature>.patch`
3. **Document everything**: Update README.md
4. **Test thoroughly**: Apply, restart gateway, verify behavior
5. **Back up originals**: The apply script does this automatically
6. **Share with the community**: Submit PRs to this repo

## Architecture

```
~/.hermes/
├── local-patches/           # Your patches live here
│   ├── *.patch              # Patch files
│   ├── *.bak                # Original file backups
│   └── last-failure.json    # Patch application results
├── scripts/
│   └── apply-local-hermes-patches.py  # Patch applier
├── hermes-agent/            # Source code (patches apply here)
│   ├── agent/
│   ├── gateway/
│   └── plugins/
└── cron/
    └── jobs.json            # Includes the patch cron job
```
