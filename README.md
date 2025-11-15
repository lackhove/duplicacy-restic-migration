# Duplicacy to Restic Migration Script

This Python script migrates Duplicacy backups to Restic by processing snapshots from newest to oldest.

## Usage

```bash
# Make the script executable (already done)
chmod +x migration.py

# Run the migration in the directory containing your duplicacy backups
./migration.py

# Run in dry-run mode to see what would be done without executing commands
./migration.py --dry-run

# Log all output to a file
./migration.py | tee migration.log
```

Or using uv directly:

```bash
uv run --python 3.13 migration.py
uv run --python 3.13 migration.py --dry-run
uv run --python 3.13 migration.py | tee migration.log
```

## What it does

1. **Lists snapshots**: Runs `duplicacy list` to get all available snapshots
2. **Processes newest first**: Sorts snapshots by timestamp (newest to oldest)
3. **Restores each snapshot**: Runs `duplicacy restore --r {revision} -hash -delete -overwrite -persist`
4. **Handles file conflicts**: If "Failed to create the file ... for in-place writing" occurs, it deletes the problematic file and retries
5. **Creates restic backup**: Runs `restic backup --one-file-system --json --tag=duplicacy --time="{timestamp}" .`

## Requirements

- Python 3.13
- `uv` (for running the script)
- `duplicacy` command available in PATH (or configure `DUPLICACY_EXECUTABLE`)
- `restic` command available in PATH (or configure `RESTIC_EXECUTABLE`)
- Proper Duplicacy environment variables set (DUPLICACY_B2_ID, DUPLICACY_B2_KEY, DUPLICACY_PASSWORD)
- Proper Restic repository configuration

## Configuration

The script uses the following constants that can be modified if the executables are not in your PATH:

```python
# Executable paths - modify these if duplicacy/restic are not in PATH
DUPLICACY_EXECUTABLE = "duplicacy"
RESTIC_EXECUTABLE = "restic"
```

## Features

- **Real-time output**: All subprocess output is displayed in real-time as it happens
- **Error handling**: Automatic retry for in-place writing errors
- **Progress tracking**: Shows which snapshot is being processed
- **Timestamp preservation**: Converts Duplicacy timestamps to Restic format
- **Tagging**: All migrated backups get the "duplicacy" tag
- **Dry-run mode**: Preview what would be done without executing commands
- **Incremental migration**: Automatically skips already migrated snapshots
- **Standard library only**: No external dependencies required

## Example Output

Normal mode:
```
Starting Duplicacy to Restic migration...
Getting list of Duplicacy snapshots...
Found 19 snapshots
Checking for already migrated snapshots...
Found 1 already migrated snapshots
Skipping already migrated snapshot: Revision 1316 from 2024-11-24 02:59:00
Will migrate 18 snapshots from newest to oldest:
  1. Revision 1659 from 2025-10-31 02:46:00
  2. Revision 1658 from 2025-10-30 02:46:00
  ...

=== Processing snapshot 1/18 ===
Revision: 1659
Timestamp: 2025-10-31 02:46:00
Running duplicacy restore for revision 1659 (attempt 1)
[STDOUT] Restoring /etc to revision 1659
[STDOUT] Downloaded chunk 1 of 150 (0.7%)
[STDOUT] Downloaded chunk 50 of 150 (33.3%)
...
Successfully restored revision 1659
Running restic backup with timestamp 2025-10-31 02:46:00
[STDOUT] Files:        1234 new,     0 changed,     0 unmodified
[STDOUT] Dirs:         567 new,     0 changed,     0 unmodified
...
Successfully created restic backup
Successfully migrated revision 1659
...
```

Dry-run mode:
```
Starting Duplicacy to Restic migration...
Getting list of Duplicacy snapshots...
Found 19 snapshots
Checking for already migrated snapshots...
Found 1 already migrated snapshots
Skipping already migrated snapshot: Revision 1316 from 2024-11-24 02:59:00
Will migrate 18 snapshots from newest to oldest:
  1. Revision 1659 from 2025-10-31 02:46:00
  ...

=== Processing snapshot 1/18 ===
Revision: 1659
Timestamp: 2025-10-31 02:46:00
Running duplicacy restore for revision 1659 (attempt 1)
[DRY RUN] Would execute: duplicacy restore --r 1659 -hash -delete -overwrite -persist
Successfully restored revision 1659
Running restic backup with timestamp 2025-10-31 02:46:00
[DRY RUN] Would execute: restic backup --one-file-system --json --tag=duplicacy --time=2025-10-31 02:46:00 .
Successfully created restic backup
Successfully migrated revision 1659
...
```