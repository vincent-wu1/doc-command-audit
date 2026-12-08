import argparse
import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys

from .storage import AuditError, parse_json


def Workspace(*args, **kwargs):
    # Keep help and actionable dependency errors available without importing parsers early.
    from .workspace import Workspace as Implementation
    return Implementation(*args, **kwargs)


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='Read-only documentation audit workbench', allow_abbrev=False)
    parser.add_argument('--output-root', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    scan = commands.add_parser('scan', allow_abbrev=False)
    source = scan.add_mutually_exclusive_group(required=True)
    source.add_argument('--file', type=Path)
    source.add_argument('--repo', type=Path)
    scan.add_argument('--all-markdown', action='store_true')
    scan.add_argument('--prefix', action='append')
    scan.add_argument('--id')
    for name in ('doctor', 'inventory'):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument('--scope', type=Path, required=True)
        if name == 'inventory':
            command.add_argument('--id')
    for name in ('extract', 'plan', 'next', 'ingest', 'validate', 'report'):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument('--run', required=True)
        if name == 'next':
            command.add_argument('--stage', choices=('audit', 'group', 'verify'), default='audit')
            command.add_argument('--task')
            command.add_argument('--json', action='store_true')
            command.add_argument('--output', help='Relative output name within this run, never a source path')
        elif name == 'ingest':
            command.add_argument('--file', type=Path, required=True)
            command.add_argument('--revise', action='store_true')
        elif name == 'validate':
            command.add_argument('--strict', choices=('review', 'verification'), default='review')
    args = parser.parse_args(argv)
    if args.output_root is None:
        parser.error('--output-root is required')
    try:
        ws = Workspace(output=args.output_root)
        if args.command == 'scan':
            from .selection import select
            run = ws.inventory(None, args.id, selection=select(args))
            ws.extract(run)
            ws.plan(run)
            result = {'run_id': run, **ws.report(run)}
        elif args.command == 'doctor':
            result = ws.doctor(args.scope)
        elif args.command == 'inventory':
            result = {'run_id': ws.inventory(args.scope, args.id)}
        elif args.command == 'next':
            result = ws.next(args.run, args.stage, args.task)
            text = json.dumps(result, ensure_ascii=False, indent=2) if args.json else result.get('prompt', result['message'] if 'message' in result else '')
            if args.output:
                print(ws.write_packet(args.run, args.output, text))
            else:
                print(text)
            return 0
        elif args.command == 'ingest':
            result = ws.ingest(args.run, parse_json(args.file.read_bytes()), args.revise)
        else:
            result = getattr(ws, args.command)(args.run)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.command == 'validate':
            return 0 if result['verification_complete' if args.strict == 'verification' else 'complete'] else 2
        if args.command == 'doctor' and not result['ready']:
            return 2
        return 0
    except (AuditError, OSError, UnicodeError, ImportError, subprocess.SubprocessError, importlib.metadata.PackageNotFoundError) as error:
        print('[ERROR] ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
