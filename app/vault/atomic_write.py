"""This app's atomic note store: the shared engine, with its own temp prefix.

**`transform_existing` is the only write this app performs** (F4): a pure
``bytes -> bytes`` transform of one already-existing note, committed through a
fixed sequence that no call site may re-invent — lock, pinned read, transform,
identity re-check, recovery snapshot, `O_EXCL` temp in the target directory,
`os.replace`, read-back verification, temp cleanup.

**The sequence lives in `app/atomic_note_store.py`**, vendored from
`pwa-template` and shared with `pwa-obsidian-daily` (#477 B). It also owns the
typed failures, which this module re-exports so every existing
``from .atomic_write import ...`` keeps working. The engine's docstring is the
place the nine steps and the no-follow traversal proof are written down; this
module is the app-specific shell around them.

**Why the copy exists at all.** A consumer imports the store from
``app.vault.atomic_write`` and nowhere else, so the engine's vendored path stays
an implementation detail. The one knob this app still owns is the temp-file
prefix: a leftover temp file is what someone would find in their vault, and the
name says which app produced it.

**`recovery_root` must live outside the vault** and be a different directory, so
a recovery snapshot can never be synced, indexed, or mistaken for a note.
`read_existing_if_exists` normalizes a transient descriptor race (Obsidian
replacing an entry mid-scan) into a typed `PathSafetyError` rather than letting
EBADF/EISDIR/EMFILE escape as a 500 that stalls startup.

The `race_hook` seam is what makes the concurrency properties testable: a test
injects a concurrent write at `after_resolution`, `before_backup`, `after_temp`,
or `before_replace` and asserts the outcome, rather than hoping for a race.
"""

from __future__ import annotations

from .. import atomic_note_store as _engine
from ..atomic_note_store import (
    ConcurrentFileChange,
    ConcurrentFileExists,
    PathSafetyError,
    PostWriteVerificationError,
)

__all__ = [
    "TEMP_PREFIX",
    "AtomicNoteStore",
    "ConcurrentFileChange",
    "ConcurrentFileExists",
    "PathSafetyError",
    "PostWriteVerificationError",
]


class AtomicNoteStore(_engine.AtomicNoteStore):
    """The shared engine with this app's temp-file prefix."""

    TEMP_PREFIX = ".pwa-cook-log-"


#: The prefix is also a module constant: tests glob a leftover file by name, and
#: a renamed prefix must fail the cleanup assertion rather than make it vacuous.
TEMP_PREFIX = AtomicNoteStore.TEMP_PREFIX
