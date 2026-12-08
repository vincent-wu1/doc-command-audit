"""Resolve a document or repository to an explicit inventory scope."""
from pathlib import PurePosixPath

from .snapshot import git
from .storage import AuditError, safe_path


def select(args):
    path = safe_path(args.file or args.repo)
    if args.file:
        if args.prefix or args.all_markdown or not path.is_file() or path.suffix.lower() != '.md':
            raise AuditError('--file requires one Markdown file and no repository filters')
        top = git(path.parent, 'rev-parse', '--show-toplevel', optional=True).decode('utf-8').strip()
        if top:
            root = safe_path(top)
            relative = path.relative_to(root).as_posix()
            if git(root, 'ls-tree', '-z', 'HEAD', '--', ':(literal)' + relative):
                entry = {'id': 'source', 'path': str(root), 'file': relative}
            else:
                entry = {'id': 'source', 'path': str(path), 'standalone': True}
        else:
            entry = {'id': 'source', 'path': str(path), 'standalone': True}
        prefixes = []
    else:
        if not path.is_dir() or (args.prefix and args.all_markdown):
            raise AuditError('--repo requires a directory and at most one filter mode')
        prefixes = args.prefix or [f'docs/{lang}/{kind}/' for lang in ('zh', 'en')
                                   for kind in ('install_guide', 'quick_start')]
        for prefix in prefixes:
            parsed = PurePosixPath(prefix)
            if not parsed.parts or parsed.is_absolute() or '..' in parsed.parts or '\\' in prefix:
                raise AuditError('Expected a repository-relative directory prefix')
        prefixes = [''] if args.all_markdown else [p.rstrip('/') + '/' for p in prefixes]
        entry = {'id': 'source', 'path': str(path)}
    return {'schema': 1, 'name': 'explicit-selection', 'strategy': 'independent-head',
            'chunk_lines': 180, 'include_prefixes': prefixes, 'repos': [entry]}
