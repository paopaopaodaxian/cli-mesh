"""Bounded discovery only. A same-name match never implies verification."""
import os


def find(cwd, missing, *, max_entries=12000, max_per_file=8) -> tuple[dict[str, list[str]], bool]:
    targets = {}
    results = {}
    for declared in missing:
        if not isinstance(declared, str):
            continue
        filename = os.path.basename(declared)
        if (
            not filename
            or declared.startswith("~")
            or os.path.isabs(declared)
            or ".." in declared.split(os.sep)
        ):
            continue
        if declared not in results:
            results[declared] = []
            targets.setdefault(filename, []).append(declared)

    if not targets:
        return results, False

    pending = [(os.fsdecode(cwd), "")]
    scanned = 0
    truncated = False
    skipped_dirs = {"node_modules", "__pycache__", "venv"}

    while pending and scanned < max_entries:
        directory, prefix = pending.pop()
        try:
            with os.scandir(directory) as scanner:
                while scanned < max_entries:
                    try:
                        entry = next(scanner)
                    except StopIteration:
                        break
                    scanned += 1
                    try:
                        if entry.is_symlink():
                            continue
                        relative = f"{prefix}/{entry.name}" if prefix else entry.name
                        if entry.is_dir(follow_symlinks=False):
                            if not entry.name.startswith(".") and entry.name not in skipped_dirs:
                                pending.append((entry.path, relative))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        truncated = True
                        continue

                    for declared in targets.get(entry.name, ()):
                        matches = results[declared]
                        if len(matches) < max_per_file:
                            matches.append(relative)
                        else:
                            truncated = True
        except OSError:
            truncated = True

    if scanned >= max_entries:
        truncated = True
    for matches in results.values():
        matches.sort()
    return results, truncated
