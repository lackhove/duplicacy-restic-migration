#!/usr/bin/env -S uv run --python 3.13 --script
"""
Duplicacy to Restic Migration Script

This script migrates Duplicacy backups to Restic by:
1. Running `duplicacy list` to get all snapshots
2. Processing snapshots from newest to oldest
3. For each snapshot: running `duplicacy restore` then `restic backup`
4. Handling in-place writing errors by deleting problematic files
5. Setting proper timestamps and tags on restic backups
"""

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import datetime

MAX_RETRIES = 20

# Executable paths - modify these if duplicacy/restic are not in PATH
DUPLICACY_EXECUTABLE = "/usr/local/bin/duplicacy"
RESTIC_EXECUTABLE = "/usr/local/bin/restic"


@dataclass(frozen=True)
class Snapshot:
    """Represents a Duplicacy snapshot with revision and timestamp."""

    name: str
    revision: int
    timestamp: datetime


# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)


def run_command(
    cmd: list[str], capture_output: bool = True
) -> subprocess.CompletedProcess[str]:
    """Run a command and return the result."""
    try:
        result = subprocess.run(
            cmd, capture_output=capture_output, text=True, check=True
        )
        # Log the output
        if result.stdout:
            logger.info(f"Command output: {' '.join(cmd)}\n{result.stdout}")
        if result.stderr:
            logger.warning(f"Command stderr: {' '.join(cmd)}\n{result.stderr}")
        return result
    except subprocess.CalledProcessError as e:
        logger.error(f"Command failed: {' '.join(cmd)}")
        logger.error(f"Exit code: {e.returncode}")
        if e.stdout:
            logger.error(f"STDOUT:\n{e.stdout}")
        if e.stderr:
            logger.error(f"STDERR:\n{e.stderr}")
        raise


def run_command_realtime(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run a command with real-time output streaming."""
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        universal_newlines=True,
    )

    stdout_lines = []
    stderr_lines = []

    def read_stdout():
        if process.stdout:
            for line in process.stdout:
                line = line.rstrip("\n")
                if line:  # Only log non-empty lines
                    stdout_lines.append(line)
                    logger.info(f"[STDOUT] {line}")

    def read_stderr():
        if process.stderr:
            for line in process.stderr:
                line = line.rstrip("\n")
                if line:  # Only log non-empty lines
                    stderr_lines.append(line)
                    logger.warning(f"[STDERR] {line}")

    # Start threads to read streams concurrently
    stdout_thread = threading.Thread(target=read_stdout, daemon=True)
    stderr_thread = threading.Thread(target=read_stderr, daemon=True)

    stdout_thread.start()
    stderr_thread.start()

    # Wait for process to complete
    return_code = process.wait()

    # Wait for threads to finish reading
    stdout_thread.join()
    stderr_thread.join()

    # Return CompletedProcess-like object
    return subprocess.CompletedProcess(
        cmd, return_code, stdout="\n".join(stdout_lines), stderr="\n".join(stderr_lines)
    )


def parse_restic_snapshots() -> set[datetime]:
    """Parse the output of `restic snapshots` to get timestamps of already migrated snapshots."""
    logger.info("Checking for already migrated snapshots...")

    cmd = [
        RESTIC_EXECUTABLE,
        "snapshots",
        "--path",
        os.getcwd(),
        "--tag=duplicacy",
        "--json",
    ]

    try:
        result = run_command(cmd, capture_output=True)
        if not result.stdout.strip():
            logger.info("No existing restic snapshots found")
            return set()

        # Parse JSON output
        snapshots_data = json.loads(result.stdout)
        migrated_timestamps = set()

        for snapshot in snapshots_data:
            # Parse the time field (format: "2024-11-24T02:59:00+01:00")
            time_str = snapshot["time"]
            # Remove timezone info and parse
            if "+" in time_str:
                time_str = time_str.split("+")[0]
            elif "Z" in time_str:
                time_str = time_str.rstrip("Z")

            # Parse the timestamp
            timestamp = datetime.fromisoformat(time_str)
            migrated_timestamps.add(timestamp)

        logger.info(f"Found {len(migrated_timestamps)} already migrated snapshots")
        return migrated_timestamps

    except subprocess.CalledProcessError as e:
        logger.warning(f"Failed to get restic snapshots: {e}")
        logger.warning("Assuming no snapshots have been migrated yet")
        return set()
    except (json.JSONDecodeError, KeyError) as e:
        logger.warning(f"Failed to parse restic snapshots output: {e}")
        logger.warning("Assuming no snapshots have been migrated yet")
        return set()


def parse_duplicacy_list() -> list[Snapshot]:
    """Parse the output of `duplicacy list` to extract snapshot information."""
    logger.info("Getting list of Duplicacy snapshots...")

    result = run_command([DUPLICACY_EXECUTABLE, "list"])
    output = result.stdout

    snapshots = []
    pattern = (
        r"Snapshot (\S+) revision (\d+) created at (\d{4}-\d{2}-\d{2} \d{2}:\d{2})"
    )

    for line in output.split("\n"):
        match = re.search(pattern, line)
        if match:
            name, revision_str, timestamp_str = match.groups()
            revision = int(revision_str)
            timestamp = datetime.strptime(timestamp_str, "%Y-%m-%d %H:%M")
            snapshots.append(Snapshot(name, revision, timestamp))

    if not snapshots:
        logger.error("No snapshots found!")
        sys.exit(1)

    # Sort by timestamp (newest first)
    snapshots.sort(key=lambda s: (s.timestamp, -s.revision), reverse=True)

    logger.info(f"Found {len(snapshots)} snapshots")
    return snapshots


def convert_timestamp(duplicacy_time: datetime) -> str:
    """Convert Duplicacy timestamp format to Restic format."""
    return duplicacy_time.strftime("%Y-%m-%d %H:%M:%S")


def run_duplicacy_restore(revision: int, dry_run: bool = False) -> bool:
    """
    Run duplicacy restore with retry logic for in-place writing errors.

    Returns True if successful, False if failed after retries.
    """
    cmd = [
        DUPLICACY_EXECUTABLE,
        "-v",
        "restore",
        "--r",
        str(revision),
        "-delete",
        "-overwrite",
        "-persist",
        "-threads=8"
    ]

    for attempt in range(MAX_RETRIES):
        try:
            logger.info(
                f"Running duplicacy restore for revision {revision} (attempt {attempt + 1})"
            )

            if dry_run:
                logger.info(f"[DRY RUN] Would execute: {' '.join(cmd)}")
                logger.info(f"Successfully restored revision {revision}")
                return True

            result = run_command_realtime(cmd)

            if result.returncode == 0:
                logger.info(f"Successfully restored revision {revision}")
                return True

            # Check for in-place writing error
            error_output = result.stdout + result.stderr
            if (
                "Failed to create the file" in error_output
                and "for in-place writing" in error_output
            ):
                # Extract file path from error message
                match = re.search(
                    r"Failed to create the file (\S+) for in-place writing",
                    error_output,
                )
                if match:
                    file_path = match.group(1)
                    logger.warning(f"In-place writing error for file: {file_path}")
                    logger.info("Deleting file and retrying...")

                    try:
                        os.remove(file_path)
                        logger.info(f"Deleted file: {file_path}")
                    except OSError as e:
                        logger.error(f"Failed to delete file {file_path}: {e}")
                        return False

                    # Continue to next attempt
                    continue

            # Other error
            logger.error("Restore failed with error:")
            return False

        except Exception as e:
            logger.error(f"Unexpected error during restore: {e}")
            return False

    logger.error(f"Restore failed after {MAX_RETRIES} attempts")
    return False


def run_restic_backup(timestamp: str, dry_run: bool = False) -> bool:
    """Run restic backup with proper tags and timestamp."""
    cmd = [
        RESTIC_EXECUTABLE,
        "backup",
        "--one-file-system",
        "--json",
        "--tag=duplicacy",
        f"--time={timestamp}",
        ".",
    ]

    try:
        logger.info(f"Running restic backup with timestamp {timestamp}")

        if dry_run:
            logger.info(f"[DRY RUN] Would execute: {' '.join(cmd)}")
            logger.info("Successfully created restic backup")
            return True

        result = run_command_realtime(cmd)

        if result.returncode == 0:
            logger.info("Successfully created restic backup")
            # Parse JSON output to show summary
            for line in result.stdout.split("\n"):
                if line.strip() and '"message_type":"summary"' in line:
                    logger.info(f"Backup summary: {line}")
            return True
        else:
            logger.error("Restic backup failed:")
            return False

    except Exception as e:
        logger.error(f"Unexpected error during restic backup: {e}")
        return False


def main(dry_run: bool = False) -> None:
    """Main migration function."""
    logger.info("Starting Duplicacy to Restic migration...")

    # Get list of snapshots
    snapshots = parse_duplicacy_list()

    if not snapshots:
        logger.error("No snapshots to migrate!")
        return

    # Get already migrated timestamps
    migrated_timestamps = parse_restic_snapshots()

    # Filter out already migrated snapshots
    snapshots_to_migrate = []
    for snapshot in snapshots:
        # Convert duplicacy timestamp to comparable format
        # duplicacy_time is naive, restic timestamps are aware
        # Compare by converting both to UTC and comparing date/time
        snapshot_utc = snapshot.timestamp.replace(tzinfo=None)
        is_migrated = any(
            abs((snapshot_utc - migrated.replace(tzinfo=None)).total_seconds())
            < 60  # Within 1 minute
            for migrated in migrated_timestamps
        )

        if is_migrated:
            logger.info(
                f"Skipping already migrated snapshot: Revision {snapshot.revision} from {snapshot.timestamp}"
            )
        else:
            snapshots_to_migrate.append(snapshot)

    if not snapshots_to_migrate:
        logger.info("All snapshots have already been migrated!")
        return

    logger.info(
        f"Will migrate {len(snapshots_to_migrate)} snapshots from newest to oldest:"
    )
    for i, snapshot in enumerate(snapshots_to_migrate, 1):
        logger.info(f"  {i}. Revision {snapshot.revision} from {snapshot.timestamp}")

    # Process each snapshot
    success_count = 0
    for i, snapshot in enumerate(snapshots_to_migrate, 1):
        logger.info(f"=== Processing snapshot {i}/{len(snapshots)} ===")
        logger.info(f"Revision: {snapshot.revision}")
        logger.info(f"Timestamp: {snapshot.timestamp}")

        # Restore from Duplicacy
        if not run_duplicacy_restore(snapshot.revision, dry_run):
            logger.error(f"Failed to restore revision {snapshot.revision}")
            sys.exit(1)

        # Backup to Restic
        restic_timestamp = convert_timestamp(snapshot.timestamp)
        if not run_restic_backup(restic_timestamp, dry_run):
            logger.error(
                f"Failed to create restic backup for revision {snapshot.revision}"
            )
            sys.exit(1)

        success_count += 1
        logger.info(f"Successfully migrated revision {snapshot.revision}")

    logger.info("=== Migration Complete ===")
    total_snapshots = len(snapshots)
    skipped_count = total_snapshots - len(snapshots_to_migrate)
    logger.info(
        f"Successfully migrated {success_count}/{len(snapshots_to_migrate)} snapshots"
    )
    if skipped_count > 0:
        logger.info(f"Skipped {skipped_count} already migrated snapshots")
    logger.info("All snapshots migrated successfully!")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migrate Duplicacy backups to Restic")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without actually executing commands",
    )

    args = parser.parse_args()
    main(dry_run=args.dry_run)
