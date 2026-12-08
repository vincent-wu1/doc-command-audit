import copy
import io
import json
import os
from pathlib import Path
import unittest
from unittest import mock

from doc_audit.config import load_baseline, load_scope
from doc_audit.storage import AuditError, fingerprint, parse_json, safe_path
from doc_audit.workspace import Workspace
from tests.support import temporary, repository, workbench, scope


class SafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.repo = repository(self.base / 'repo', {'docs/zh/install_guide/a.md': '# Install\n'})
        self.root = workbench(self.base / 'workbench')
        self.config = scope(self.root / 'scope.yaml', [('repo', self.repo)])
        self.ws = Workspace(self.root)

    def test_duplicate_json_and_nan_rejected(self):
        for raw in ('{"a":1,"a":2}', '{"a":NaN}', '[Infinity]'):
            with self.subTest(raw=raw), self.assertRaises(AuditError):
                parse_json(raw)

    def test_duplicate_yaml_keys_and_unsafe_yaml_tags_rejected(self):
        self.config.write_text('schema: 1\nschema: 2\n', encoding='utf-8')
        with self.assertRaises(AuditError):
            load_scope(self.config)
        self.config.write_text('!!python/object:os.system {}', encoding='utf-8')
        with self.assertRaises(AuditError):
            load_scope(self.config)

    def test_baseline_human_machine_agreement(self):
        self.assertEqual(len(load_baseline(self.root)), 40)
        file = self.root / 'baseline/checks-v1.1.json'
        data = parse_json(file.read_bytes())
        data['checks'][0]['title'] = 'silently different'
        file.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaises(AuditError):
            self.ws.inventory(self.config)
        for invalid in ([], 'invalid', {'version': '1.1', 'checks': [], 'unexpected': True}):
            file.write_text(json.dumps(invalid), encoding='utf-8')
            with self.subTest(invalid=invalid), self.assertRaises(AuditError):
                self.ws.inventory(self.config)

    def test_changed_live_policy_does_not_rewrite_old_run(self):
        first = self.ws.inventory(self.config)
        old_digest = self.ws.load(first)[0]['input_digest']
        (self.root / 'policy.md').write_text('new policy', encoding='utf-8')
        second = self.ws.inventory(self.config)
        self.assertNotEqual(old_digest, self.ws.load(second)[0]['input_digest'])
        self.assertEqual(old_digest, self.ws.load(first)[0]['input_digest'])
        self.assertNotEqual((self.root / 'runs' / first / 'inputs/policy.md').read_text(encoding='utf-8'), 'new policy')

    def test_corrupt_ledger_is_not_used(self):
        run = self.ws.inventory(self.config)
        file = self.root / 'runs' / run / 'state.json'
        data = parse_json(file.read_bytes())
        data['payload']['planned'] = True
        file.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaisesRegex(AuditError, 'integrity'):
            self.ws.load(run)

    def test_packet_export_cannot_overwrite_metadata_or_source(self):
        run = self.ws.inventory(self.config)
        before = (self.root / 'runs' / run / 'state.json').read_bytes()
        exported = Path(self.ws.write_packet(run, 'state.json', 'packet'))
        self.assertEqual(exported.parent.name, 'packets')
        self.assertEqual((self.root / 'runs' / run / 'state.json').read_bytes(), before)
        for name in ('../manifest.json', '/absolute', 'snapshots/file.md'):
            with self.subTest(name=name), self.assertRaises(AuditError):
                self.ws.write_packet(run, name, 'bad')
        with self.assertRaises(AuditError):
            self.ws.write_packet(run, 'state.json', 'different')

    def test_ancestor_symlink_refused_even_without_symlink_privileges(self):
        marker = self.base / 'linked'
        original = Path.is_symlink
        with mock.patch.object(Path, 'is_symlink', lambda p: p == marker or original(p)):
            with self.assertRaises(AuditError):
                safe_path(marker / 'file')

    def test_empty_scope_match_is_not_a_completed_run(self):
        config = scope(self.root / 'empty.yaml', [('repo', self.repo)], include_prefixes=['docs/en/quick_start/'])
        run = self.ws.inventory(config)
        self.assertEqual(self.ws.validate(run)['documents'], 0)
        self.assertFalse(self.ws.validate(run)['complete'])

    def test_receipt_tampering_is_detected(self):
        run = self.ws.inventory(self.config)
        self.ws.extract(run)
        self.ws.plan(run)
        result = self.ws.next(run)['template']
        result['reason'] = 'Fixture read'
        self.ws.ingest(run, result)
        record = self.ws.load(run)[1]['results'][result['task_id']]
        receipt = self.root / 'runs' / run / 'results' / result['task_id'] / (record['digest'] + '.json')
        receipt.write_text('{}', encoding='utf-8')
        with self.assertRaisesRegex(AuditError, 'receipt'):
            self.ws.load(run)

    def test_cli_returns_nonzero_for_incomplete_and_invalid_result(self):
        from doc_audit.__main__ import main
        run = self.ws.inventory(self.config)
        with mock.patch('doc_audit.__main__.Workspace', return_value=self.ws), \
                mock.patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(main(['--output-root', str(self.root), 'validate', '--run', run]), 2)
        with mock.patch('doc_audit.__main__.Workspace', return_value=self.ws), \
                mock.patch('sys.stderr', new_callable=io.StringIO) as errors:
            self.assertEqual(main(['--output-root', str(self.root), 'validate', '--run', '../secret']), 1)
            self.assertNotIn('Traceback', errors.getvalue())

    def test_authoritative_results_not_unlocked_jsonl_views(self):
        run = self.ws.inventory(self.config)
        (self.root / 'runs' / run / 'tasks.jsonl').write_text('{"status":"completed"}', encoding='utf-8')
        self.assertFalse(self.ws.validate(run)['complete'])

    def test_agent_cannot_turn_an_optional_check_into_high_severity_defect(self):
        run = self.ws.inventory(self.config)
        self.ws.extract(run)
        self.ws.plan(run)
        packet = self.ws.next(run)
        doc = packet['context']['document']
        ref = {key: doc[key] for key in ('commit', 'path', 'sha256')} | {
            'doc_id': doc['id'], 'start': 1, 'end': 1, 'quote': '# Install'}
        result = packet['template']
        result.update(reason='Test', findings=[{'title': 'Test', 'check_ids': ['DOC-10'], 'category': 'correctness',
                                               'severity': 'high', 'impact': 'Test', 'recommendation': 'Test', 'evidence': [ref]}])
        with self.assertRaises(AuditError):
            self.ws.ingest(run, result)

    def test_remote_credentials_are_not_recorded(self):
        from doc_audit.snapshot import remote_url
        self.assertEqual(remote_url(b'https://demo:example-secret@host.invalid/repo?token=demo'),
                         'https://host.invalid/repo')
        self.assertEqual(remote_url(b'private-user@host.invalid:repo.git'), 'host.invalid:repo.git')

    def test_atomic_write_failure_preserves_the_original(self):
        from doc_audit.storage import write_bytes
        file = self.root / 'existing'
        file.write_bytes(b'original')
        with mock.patch('doc_audit.storage.os.replace', side_effect=OSError('injected replace failure')):
            with self.assertRaises(OSError):
                write_bytes(file, b'changed')
        self.assertEqual(file.read_bytes(), b'original')
        self.assertEqual(list(self.root.glob('.audit-write-*')), [])

    def test_removing_a_lock_entry_cannot_disable_input_verification(self):
        run = self.ws.inventory(self.config)
        path = self.root / 'runs' / run / 'baseline-lock.json'
        data = parse_json(path.read_bytes())
        data['files'].pop('inputs/policy.md')
        path.write_text(json.dumps(data), encoding='utf-8')
        with self.assertRaisesRegex(AuditError, 'lock fingerprint'):
            self.ws.load(run)
