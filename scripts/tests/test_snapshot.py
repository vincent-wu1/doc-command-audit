import json
from pathlib import Path
import unittest

from doc_audit.storage import AuditError
from doc_audit.workspace import Workspace
from tests.support import temporary, repository, workbench, scope, git


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.repo = repository(root / 'source space', {
            'README.md': '# Excluded', 'docs/zh/user_guide/a.md': '# Excluded',
            'docs/zh/quick_start/a.md': '# 入门\n\n## FAQ\n内容\n',
            'docs/en/install_guide/b.md': '# Install\n',
            'examples/input.json': '{}'})
        self.root = workbench(root / 'workbench')
        self.scope = scope(self.root / 'scope.yaml', [('sample', self.repo)])
        self.ws = Workspace(self.root)

    def test_freeze_committed_docs_and_record_exclusions(self):
        before = git(self.repo, 'status', '--porcelain')
        run = self.ws.inventory(self.scope, 'test-run')
        manifest, state = self.ws.load(run)
        self.assertEqual(len(manifest['documents']), 2)
        self.assertEqual(len(state['exclusions']), 2)
        doc = next(d for d in manifest['documents'] if d['path'].endswith('a.md'))
        self.assertIn('## FAQ', self.ws.source(run, doc['id']))
        self.assertEqual(before, git(self.repo, 'status', '--porcelain'))

    def test_uncommitted_and_later_commit_do_not_change_snapshot(self):
        run = self.ws.inventory(self.scope, 'frozen')
        doc = self.ws.load(run)[0]['documents'][0]
        old = self.ws.source(run, doc['id'])
        target = self.repo / doc['path']
        target.write_text('# later', encoding='utf-8')
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'later')
        self.assertEqual(self.ws.source(run, doc['id']), old)
        self.assertNotEqual(doc['commit'], git(self.repo, 'rev-parse', 'HEAD'))

    def test_missing_repo_is_blocked_not_disappeared(self):
        config = scope(self.root / 'missing.yaml', [('sample', self.repo), ('missing', self.root.parent / 'absent')])
        run = self.ws.inventory(config)
        manifest, _ = self.ws.load(run)
        self.assertEqual(len(manifest['repos']), 2)
        self.assertEqual(manifest['repos'][1]['status'], 'blocked')
        self.assertFalse(self.ws.validate(run)['complete'])

    def test_reject_run_traversal_and_source_output_overlap(self):
        for name in ('../outside', '.', '/absolute'):
            with self.subTest(name=name), self.assertRaises(AuditError):
                self.ws.inventory(self.scope, name)
        overlapping = scope(self.root / 'bad.yaml', [('bad', self.root)])
        with self.assertRaises(AuditError):
            self.ws.inventory(overlapping)

    def test_corrupt_snapshot_and_state_are_rejected(self):
        run = self.ws.inventory(self.scope)
        manifest, _ = self.ws.load(run)
        snapshot = self.root / 'runs' / run / manifest['documents'][0]['snapshot']
        snapshot.write_text('tampered', encoding='utf-8')
        with self.assertRaises(AuditError):
            self.ws.load(run)

    def test_invalid_scope_duplicate_repo_unknown_keys_and_reused_run(self):
        for extra in ({'strategy': 'latest'}, {'unknown': True}, {'chunk_lines': 0}):
            with self.subTest(extra=extra):
                config = scope(self.root / 'bad.yaml', [('sample', self.repo)], **extra)
                with self.assertRaises(AuditError):
                    self.ws.inventory(config)
        config = scope(self.root / 'duplicate.yaml', [('a', self.repo), ('b', self.repo)])
        with self.assertRaises(AuditError):
            self.ws.inventory(config)
        self.ws.inventory(self.scope, 'once')
        with self.assertRaises(AuditError):
            self.ws.inventory(self.scope, 'once')

    def test_non_utf8_and_git_symlink_are_blocked_not_silently_skipped(self):
        invalid = self.repo / 'docs/zh/quick_start/invalid.md'
        invalid.write_bytes(b'\xff\xfe\x80')
        git(self.repo, 'add', '.')
        oid = git(self.repo, 'rev-parse', 'HEAD:README.md')
        git(self.repo, 'update-index', '--add', '--cacheinfo', '120000,' + oid + ',docs/zh/quick_start/link.md')
        git(self.repo, 'commit', '-qm', 'bad input fixture')
        run = self.ws.inventory(self.scope)
        manifest, _ = self.ws.load(run)
        blocked = [d for d in manifest['documents'] if d['status'] == 'blocked']
        self.assertEqual(len(blocked), 2)
        self.assertTrue(any('not_a_regular_file' in d['reason'] for d in blocked))
        self.ws.extract(run)
        self.assertFalse(self.ws.validate(run)['complete'])

    def test_nested_repo_gitlink_is_not_recursively_double_counted(self):
        child = repository(self.repo / 'child', {'docs/en/quick_start/c.md': '# Child\n'})
        old = git(child, 'rev-parse', 'HEAD')
        git(self.repo, 'update-index', '--add', '--cacheinfo', '160000,' + old + ',child')
        git(self.repo, 'commit', '-qm', 'gitlink fixture')
        (child / 'docs/en/quick_start/c.md').write_text('# New child\n', encoding='utf-8')
        git(child, 'add', '.')
        git(child, 'commit', '-qm', 'independent child')
        config = scope(self.root / 'nested.yaml', [('parent', self.repo), ('child', child)])
        run = self.ws.inventory(config)
        manifest, _ = self.ws.load(run)
        self.assertEqual(len(manifest['documents']), 3)
        self.assertEqual(manifest['repos'][1]['parent_gitlink'], old)
        self.assertTrue(manifest['repos'][1]['warnings'])
