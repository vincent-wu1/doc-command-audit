import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def temporary():
    base = Path(os.environ['LOCALAPPDATA']) / 'Temp/opencode' if os.name == 'nt' else None
    return tempfile.TemporaryDirectory(prefix='doc-audit-test-', dir=base)


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], encoding='utf-8').strip()


def repository(path, files):
    path.mkdir(parents=True)
    git(path, 'init', '-q')
    git(path, 'config', 'user.name', 'Audit Fixture')
    git(path, 'config', 'user.email', 'fixture@example.invalid')
    git(path, 'config', 'core.autocrlf', 'false')
    for name, text in files.items():
        file = path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding='utf-8')
    git(path, 'add', '.')
    git(path, 'commit', '-qm', 'fixture')
    return path


def workbench(path):
    path.mkdir(parents=True)
    for name in ('baseline', 'prompts', 'calibration'):
        shutil.copytree(ROOT / name, path / name)
    shutil.copyfile(ROOT / 'policy.md', path / 'policy.md')
    return path


def scope(path, repos, **extra):
    data = {'schema': 1, 'name': 'fixture', 'strategy': 'independent-head',
            'include_prefixes': ['docs/zh/install_guide/', 'docs/en/install_guide/',
                                 'docs/zh/quick_start/', 'docs/en/quick_start/'],
            'chunk_lines': 40, 'repos': [{'id': name, 'path': str(repo)} for name, repo in repos]}
    data.update(extra)
    path.write_text(json.dumps(data), encoding='utf-8')
    return path
