"""Read Git objects only. Never checkout, fetch, execute examples or read worktree documents."""
import subprocess
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .storage import AuditError, digest, fingerprint, inside, safe_path, write_bytes


def git(repo, *args, optional=False):
    result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, timeout=120,
                            env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0', 'GIT_NO_LAZY_FETCH': '1'})
    if result.returncode and not optional:
        raise AuditError('Read-only Git operation failed: ' + ' '.join(args[:2]))
    return result.stdout


def remote_url(raw):
    value = raw.decode('utf-8', errors='replace').strip()
    if '://' in value:
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.netloc.rsplit('@', 1)[-1], parts.path, '', ''))
    if '@' in value:
        return value.split('@', 1)[-1]  # SCP-style URL: omit the login entirely.
    return value


def freeze(root, run_dir, scope):
    repos, documents, exclusions = [], [], []
    trees = {}
    for entry in scope['repos']:
        if entry.get('standalone'):
            continue
        path = safe_path(entry['path'])
        if root.is_relative_to(path) or path.is_relative_to(root):
            raise AuditError('Workbench/output overlaps a source repository: ' + str(path))
    for entry in scope['repos']:
        repo = dict(entry, status='blocked', reason='', warnings=[])
        repos.append(repo)
        try:
            path = safe_path(entry['path'])
            if entry.get('standalone'):
                content = path.read_bytes()
                sha = digest(content)
                content_text = content.decode('utf-8-sig')
                snapshot = 'snapshots/' + entry['id'] + '/' + path.name
                write_bytes(inside(run_dir, snapshot), content)
                repo.update(status='ready', commit=sha, branch='standalone')
                documents.append({'id': 'D-' + fingerprint([entry['id'], sha, path.name])[:20],
                                  'repo': entry['id'], 'commit': sha, 'path': path.name, 'snapshot': snapshot,
                                  'sha256': sha, 'lines': len(content_text.splitlines()), 'status': 'ready',
                                  'language': 'unknown', 'source_kind': 'local-file', 'reason': ''})
                trees[entry['id']] = {}
                continue
            top = safe_path(git(path, 'rev-parse', '--show-toplevel').decode('utf-8').strip())
            if top != path:
                raise AuditError('Configured path is not the repository root')
            commit = git(path, 'rev-parse', 'HEAD').decode('ascii').strip()
            repo.update(commit=commit, branch=git(path, 'branch', '--show-current').decode('utf-8').strip(),
                        origin=remote_url(git(path, 'remote', 'get-url', 'origin', optional=True)))
            entries = {}
            for record in git(path, 'ls-tree', '-rz', '--full-tree', commit).split(b'\0'):
                if record:
                    info, name = record.split(b'\t', 1)
                    mode, kind, oid = info.decode('ascii').split()
                    name = name.decode('utf-8')
                    if '..' in Path(name).parts or '\\' in name or name.startswith('/'):
                        raise AuditError('Unsupported Git tree path')
                    entries[name] = {'mode': mode, 'kind': kind, 'oid': oid}
            trees[entry['id']] = entries
            repo['status'] = 'ready'
            for name, item in sorted(entries.items()):
                if not name.lower().endswith('.md'):
                    continue
                selected = entry.get('file') == name if 'file' in entry else any(
                    name.startswith(prefix) for prefix in scope['include_prefixes'])
                if not selected:
                    exclusions.append({'repo': entry['id'], 'commit': commit, 'path': name, 'reason': 'out_of_scope'})
                    continue
                doc = {'id': 'D-' + fingerprint([entry['id'], commit, name])[:20], 'repo': entry['id'],
                       'commit': commit, 'path': name, 'blob_oid': item['oid'], 'status': 'blocked', 'reason': '',
                       'language': 'zh' if '/zh/' in name else 'en' if '/en/' in name else 'unknown'}
                documents.append(doc)
                if item['mode'] not in ('100644', '100755') or item['kind'] != 'blob':
                    doc['reason'] = 'not_a_regular_file; links are not followed'
                    continue
                try:
                    content = git(path, 'cat-file', 'blob', item['oid'])
                    text = content.decode('utf-8-sig')
                    doc.update(snapshot='snapshots/' + entry['id'] + '/' + name,
                               sha256=digest(content), lines=len(text.splitlines()), status='ready')
                    write_bytes(inside(run_dir, doc['snapshot']), content)
                except (AuditError, UnicodeError, OSError) as error:
                    doc['status'], doc['reason'] = 'blocked', str(error)
            if not any(d['repo'] == entry['id'] for d in documents):
                repo['warnings'].append('No documents matched the explicit scope')
        except (AuditError, OSError, UnicodeError, subprocess.TimeoutExpired) as error:
            repo['status'], repo['reason'] = 'blocked', str(error)
    for parent in repos:
        if parent['status'] != 'ready':
            continue
        for child in repos:
            if child is parent or child['status'] != 'ready':
                continue
            try:
                relative = Path(child['path']).relative_to(Path(parent['path'])).as_posix()
            except ValueError:
                continue
            link = trees[parent['id']].get(relative)
            if link and link['mode'] == '160000':
                child['parent_gitlink'] = link['oid']
                if link['oid'] != child['commit']:
                    child['warnings'].append('HEAD differs from parent gitlink; independent-head strategy is explicit')
    return repos, documents, exclusions, trees
