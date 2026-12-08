"""Strict input parsing, path confinement and atomic local persistence."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


class AuditError(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')


def fingerprint(value):
    return digest(encoded(value))


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AuditError('Duplicate JSON key: ' + key)
        result[key] = value
    return result


def parse_json(data):
    try:
        return json.loads(data, object_pairs_hook=_unique,
                          parse_constant=lambda value: (_ for _ in ()).throw(AuditError('Invalid number: ' + value)))
    except (ValueError, UnicodeError) as error:
        raise AuditError('Invalid JSON: ' + str(error)) from error


def safe_path(value):
    path = Path(value).expanduser()
    if '..' in path.parts:
        raise AuditError('Parent traversal is not allowed: ' + str(path))
    path = Path(os.path.abspath(path))
    for part in reversed((path, *path.parents)):
        if part.is_symlink() or (hasattr(part, 'is_junction') and part.is_junction()):
            raise AuditError('Refusing a symlink/junction: ' + str(part))
        if part.exists() and not (part.is_dir() or part.is_file()):
            raise AuditError('Refusing a special file: ' + str(part))
    return path


def inside(root, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or '\\' in relative:
        raise AuditError('Expected a relative POSIX path')
    target = safe_path(root / relative)
    if not target.is_relative_to(root):
        raise AuditError('Path escapes its root: ' + relative)
    return target


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}', value):
        raise AuditError('Invalid identifier: ' + str(value))
    return value


def write_bytes(path, data):
    path = safe_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.audit-write-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def write_json(path, value):
    write_bytes(path, encoded(value))


def write_jsonl(path, values):
    data = ''.join(json.dumps(v, ensure_ascii=False, sort_keys=True, allow_nan=False) + '\n' for v in values)
    write_bytes(path, data.encode('utf-8'))


@contextmanager
def lock(directory):
    path = safe_path(directory / '.audit.lock')
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as error:
        raise AuditError('Run is locked; inspect active/interrupted writers before retrying: ' + str(path)) from error
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(str(os.getpid()))
        yield
    finally:
        path.unlink()
