"""Three-way merging of ordinary lists, with versioned upstream baselines."""

from __future__ import annotations

import base64
import difflib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath

STATE_FILE = ".zapret-monitor-lists.json"


def is_list(rel):
    path = PurePosixPath(rel)
    return (len(path.parts) > 1 and path.parts[0].lower() == "lists"
            and path.suffix.lower() == ".txt"
            and not any(word in path.name.lower() for word in ("hosts", "ipset")))


def encode(data):
    return base64.b64encode(data).decode("ascii") if data is not None else None


def decode(data):
    return base64.b64decode(data, validate=True) if data is not None else None


def load(root):
    path = Path(root) / STATE_FILE
    if not path.exists():
        return {"version": 1, "files": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("version") != 1 or not isinstance(state.get("files"), dict):
            raise ValueError("неизвестный формат")
        from .paths import safe_name
        for rel, entry in state["files"].items():
            if not safe_name(rel) or not is_list(rel) or not isinstance(entry, dict):
                raise ValueError("неверный путь списка")
            decode(entry["base"])
            if "pending" in entry:
                decode(entry["pending"])
        return state
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise RuntimeError(f"Повреждена история объединения списков: {path}. Удалите этот файл, чтобы начать объединение заново.") from exc


def save(root, state):
    path = Path(root) / STATE_FILE
    temp = path.with_suffix(".tmp")
    try:
        temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _changes(base, other):
    return [(i, j, other[a:b]) for tag, i, j, a, b
            in difflib.SequenceMatcher(None, base, other, autojunk=False).get_opcodes()
            if tag != "equal"]


def merge(base, local, incoming):
    """Return (bytes-or-None, conflict); None denotes deletion of a file."""
    if local == incoming:
        return local, False
    if local == base:
        return incoming, False
    if incoming == base:
        return local, False
    if local is None or incoming is None:
        return local, True
    try:
        old = (base or b"").decode("utf-8-sig").splitlines()
        ours = local.decode("utf-8-sig").splitlines()
        theirs = incoming.decode("utf-8-sig").splitlines()
    except UnicodeError:
        return local, True
    left, right = _changes(old, ours), _changes(old, theirs)
    edits = list(left)
    for start, end, lines in right:
        handled = False
        for index, (a, b, own) in enumerate(left):
            if start == end == a == b:
                edits[index] = (a, b, own + [line for line in lines if line not in own])
                handled = True
                break
            if (a, b, own) == (start, end, lines):
                handled = True
                break
            overlap = max(a, start) < min(b, end)
            overlap |= a == b and start < a < end
            overlap |= start == end and a < start < b
            if overlap:
                return local, True
        if not handled:
            edits.append((start, end, lines))
    merged, cursor = [], 0
    for start, end, lines in sorted(edits, key=lambda item: (item[0], item[1])):
        merged.extend(old[cursor:start])
        merged.extend(lines)
        cursor = end
    merged.extend(old[cursor:])
    # Domain/IP lists are sets of entries; leave comments and blank lines alone.
    seen, unique = set(), []
    for line in merged:
        key = line.strip().casefold()
        if key and not key.startswith(("#", ";")):
            if key in seen:
                continue
            seen.add(key)
        unique.append(line)
    newline = "\r\n" if b"\r\n" in local else "\n"
    return (newline.join(unique) + (newline if unique else "")).encode("utf-8"), False


class ListMerge:
    def __init__(self, root):
        self.root = Path(root)
        self.state = load(root)
        self.local = {p.relative_to(self.root).as_posix(): p.read_bytes()
                      for p in (self.root / "lists").rglob("*")
                      if p.is_file() and is_list(p.relative_to(self.root).as_posix())}
        self.report = []
        self.expected = {}

    def apply(self, incoming, log):
        entries = {}
        self.report = []
        self.expected = {}
        for rel in sorted(set(self.local) | set(incoming) | set(self.state["files"])):
            prior = self.state["files"].get(rel)
            local, remote = self.local.get(rel), incoming.get(rel)
            if prior is not None and "pending" not in prior:
                result, conflict = merge(decode(prior["base"]), local, remote)
            elif local == remote or local is None and prior is None:
                result, conflict = remote, False
            elif remote is None and prior is None:
                result, conflict = local, False  # Local-only list, not a vendor file.
            else:
                result, conflict = local, True
            entry = {"base": encode(remote)}
            if conflict:
                entry = {"base": prior.get("base") if prior else None,
                         "pending": encode(remote),
                         "reason": "Пересекающиеся изменения или удаление файла" if prior and "pending" not in prior
                         else "Нет подтверждённой исходной версии списка"}
                self.report.append(rel)
                log(f"[WARN] {rel}: сохранена ваша версия. Откройте «Изменения списков…».")
            else:
                log(f"[monitor] {rel}: изменения списка объединены.")
            entries[rel] = entry
            target = self.root / rel
            if result is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(result)
            self.expected[rel] = hashlib.sha256(result).hexdigest() if result is not None else None
        save(self.root, {"version": 1, "files": entries})


def verify(root, expected):
    for rel, digest in expected.items():
        path = Path(root) / rel
        actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        if actual != digest:
            raise RuntimeError(f"После обновления изменён объединённый список: {rel}")


def resolve(root, rel, use_incoming):
    state = load(root)
    entry = state["files"][rel]
    incoming = decode(entry["pending"])
    path = Path(root) / rel
    previous = path.read_bytes() if path.is_file() else None
    if use_incoming:
        if incoming is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(incoming)
    state["files"][rel] = {"base": encode(incoming)}
    try:
        save(root, state)
    except OSError:
        if use_incoming:
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(previous)
        raise
