# Frontend integrity checker

`integrity_checker.py` compares the live web client in `python_backend/web`
with the trusted snapshot in `trusted_web/`. Modified or missing regular files
are restored atomically. Unexpected files are reported but never deleted.

## Quick start

From the project root:

```bat
python integrity_checker.py
```

- Exit code `0`: everything matches (or was restored).
- Exit code `1`: unexpected/unsafe files, a dry-run would change something, or
  a restore failed.
- Exit code `2`: configuration or trusted-snapshot problem.

Report-only mode:

```bat
python integrity_checker.py --dry-run
```

Foreground watch mode (no service, task, registry entry or startup shortcut is
created by the checker):

```bat
python integrity_checker.py --watch --interval 60
```

Stop it with `Ctrl+C`. If you want it to run automatically, create your own
Task Scheduler entry or terminal session. This is intentionally not installed
by the script.

## Updating the trusted snapshot

After a deliberate frontend release, verify the new files and refresh the
snapshot:

```bat
python integrity_checker.py --update-trusted --yes
```

The update is staged in a temporary sibling directory, checked for links and
read errors, then swapped into place. The old snapshot is removed only after
the new one is in place.

## Safety properties

- Symlinks, junctions and other Windows reparse points are never followed.
- Paths are checked lexically and component-by-component before any write.
- Files are read as bytes only; nothing discovered in the web folder is
  executed or imported.
- Restores use a temporary sibling file plus `os.replace` (atomic on the same
  volume).
- Logs contain UTC timestamps, relative paths and SHA-256 hashes. They do not
  include environment variables, account names, absolute paths or file
  contents.
- The log must be outside both the web and trusted directories.
- The web and trusted directories must not overlap.

## Tests

```bat
python -m unittest -v test_integrity_checker.py
```

The tests use temporary directories. Symlink coverage is skipped when Windows
does not permit the test process to create one.
