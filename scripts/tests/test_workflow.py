import copy
from pathlib import Path
import unittest

from doc_audit.storage import AuditError, lock
from doc_audit.workspace import Workspace
from tests.support import temporary, repository, workbench, scope


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = temporary()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        repo = repository(root / 'source', {'docs/zh/quick_start/a.md': '# Install for fixture version\n\n执行 `mkdir /work` 准备目录。\n'})
        self.root = workbench(root / 'workbench')
        self.ws = Workspace(self.root)
        self.run = self.ws.inventory(scope(self.root / 'scope.yaml', [('repo', repo)]))
        self.ws.extract(self.run)
        self.ws.plan(self.run)

    def packet(self, stage='audit', task=None):
        return self.ws.next(self.run, stage, task)

    def reference(self, doc_id=None, start=1, end=1):
        manifest, _ = self.ws.load(self.run)
        doc = next(d for d in manifest['documents'] if doc_id is None or d['id'] == doc_id)
        lines = self.ws.source(self.run, doc['id']).splitlines()
        return {key: doc[key] for key in ('commit', 'path', 'sha256')} | {
            'doc_id': doc['id'], 'start': start, 'end': end, 'quote': '\n'.join(lines[start - 1:end])}

    def complete_ready_audit(self, candidate=False):
        while True:
            packet = self.packet()
            if not packet['task']:
                break
            result = packet['template']
            result['reason'] = 'Protocol fixture only; not a real corpus semantic assessment'
            if packet['task']['kind'] == 'document':
                for row in result['checks']:
                    row.update(status='na', reason='Fixture has no corresponding operation or claim')
                result['checks'][0].update(status='pass', reason='Fixture heading explicitly names a version', evidence=[self.reference()])
            if candidate and packet['task']['kind'] == 'chunk':
                result['findings'] = [{'title': 'Fixture candidate', 'check_ids': ['DOC-03'], 'category': 'correctness',
                                       'severity': 'low', 'impact': 'Fixture impact', 'recommendation': 'Fixture review',
                                       'evidence': [self.reference()]}]
            self.ws.ingest(self.run, result)

    def test_incomplete_report_cannot_claim_completion(self):
        summary = self.ws.validate(self.run)
        self.assertFalse(summary['complete'])
        report = self.ws.report(self.run)
        self.assertIn('全量语义审查未完成', Path(report['report']).read_text(encoding='utf-8'))
        self.assertEqual(summary['expected_check_results'], 40)

    def test_full_small_fixture_pipeline_and_confirmed_finding(self):
        self.complete_ready_audit(candidate=True)
        group = self.packet('group')['template']
        group['reason'] = 'All fixture fragments inspected; no duplicate group'
        self.ws.ingest(self.run, group)
        verify = self.packet('verify')['template']
        verify.update(reason='Fixture evidence confirmed', decision='confirm', evidence=[self.reference()])
        self.ws.ingest(self.run, verify)
        summary = self.ws.validate(self.run)
        self.assertTrue(summary['complete'])
        self.assertTrue(summary['verification_complete'])
        self.assertEqual(len(summary['confirmed_findings']), 1)
        self.assertEqual(len(self.ws.load(self.run)[1]['results']), 4)

    def test_template_cannot_be_submitted_unchanged(self):
        with self.assertRaises(AuditError):
            self.ws.ingest(self.run, self.packet()['template'])

    def test_unknown_task_stale_fingerprint_and_unready_stage_rejected(self):
        result = self.packet()['template']
        result['reason'] = 'Test'
        for change in ({'task_id': 'made-up'}, {'input_digest': 'outdated'}):
            with self.subTest(change=change), self.assertRaises(AuditError):
                self.ws.ingest(self.run, result | change)
        self.assertIsNone(self.packet('group')['task'])

    def test_forged_evidence_path_commit_range_and_quote_rejected(self):
        result = self.packet()['template']
        result['reason'] = 'Test'
        finding = {'title': 'Test', 'check_ids': ['DOC-03'], 'category': 'correctness', 'severity': 'medium',
                   'impact': 'Test', 'recommendation': 'Test', 'evidence': [self.reference()]}
        for change in ({'path': '../secret'}, {'commit': 'different'}, {'end': 999}, {'quote': 'invented'}):
            bad = copy.deepcopy(finding)
            bad['evidence'][0].update(change)
            with self.subTest(change=change), self.assertRaises(AuditError):
                self.ws.ingest(self.run, result | {'findings': [bad]})

    def test_revision_invalidates_dependent_summaries_and_keeps_history(self):
        chunk = self.packet()
        self.complete_ready_audit()
        group = self.packet('group')['template']
        group['reason'] = 'Reviewed'
        self.ws.ingest(self.run, group)
        original = chunk['template']
        original['reason'] = 'Revised observation'
        with self.assertRaises(AuditError):
            self.ws.ingest(self.run, original)
        outcome = self.ws.ingest(self.run, original, revise=True)
        self.assertEqual(len(outcome['invalidated_tasks']), 2)
        self.assertFalse(self.ws.validate(self.run)['complete'])
        self.assertGreaterEqual(len(self.ws.load(self.run)[1]['history']), 3)

    def test_idempotent_ingest_and_lock_conflict(self):
        result = self.packet()['template']
        result['reason'] = 'Reviewed'
        self.ws.ingest(self.run, result)
        self.assertEqual(self.ws.ingest(self.run, result)['status'], 'reused')
        with lock(self.ws.run_path(self.run)), self.assertRaises(AuditError):
            self.ws.plan(self.run)

    def test_all_na_and_missing_check_rejected(self):
        chunk = self.packet()['template']
        chunk['reason'] = 'Read'
        self.ws.ingest(self.run, chunk)
        summary = self.packet()['template']
        summary['reason'] = 'Reviewed'
        for row in summary['checks']:
            row.update(status='na', reason='No trigger')
        with self.assertRaises(AuditError):
            self.ws.ingest(self.run, summary)
        summary['checks'].pop()
        with self.assertRaises(AuditError):
            self.ws.ingest(self.run, summary)

    def test_blocked_result_can_be_explicitly_retried(self):
        packet = self.packet()
        blocked = {key: packet['template'][key] for key in ('task_id', 'input_digest', 'status', 'reason')}
        blocked.update(status='blocked', reason='Needs contextual evidence')
        self.ws.ingest(self.run, blocked)
        self.assertIsNone(self.packet()['task'])
        retry = self.packet(task=packet['task']['id'])['template']
        retry['reason'] = 'Read in full'
        self.ws.ingest(self.run, retry, revise=True)
        self.assertIsNotNone(self.packet()['task'])

    def test_agent_can_add_semantic_fragment_beyond_keyword_matches(self):
        result = self.packet()['template']
        result['reason'] = 'Read'
        result['fragments'] = [{'evidence': self.reference(), 'intent': 'Additional semantic input', 'role_hint': 'prepare'}]
        self.ws.ingest(self.run, result)
        from doc_audit.workflow import all_fragments
        items = all_fragments(self.ws.load(self.run)[1])
        self.assertTrue(any(item.get('intent') == 'Additional semantic input' for item in items))

    def test_document_can_inherit_its_chunk_candidate_without_duplicate_findings(self):
        packet = self.packet()
        result = packet['template']
        result['reason'] = 'Read'
        result['findings'] = [{'title': 'Candidate', 'check_ids': ['DOC-03'], 'category': 'correctness', 'severity': 'low',
                               'impact': 'Fixture', 'recommendation': 'Fixture', 'evidence': [self.reference()]}]
        self.ws.ingest(self.run, result)
        summary = self.packet()['template']
        summary['reason'] = 'Inherited finding'
        for row in summary['checks']:
            row.update(status='na', reason='No corresponding fixture operation')
        summary['checks'][2].update(status='fail', reason='Inherited chunk candidate', evidence=[self.reference()])
        self.ws.ingest(self.run, summary)
        self.assertEqual(self.ws.validate(self.run)['candidates'], 1)

    def test_cross_run_result_is_rejected_even_with_identical_sources(self):
        packet = self.packet()
        result = packet['template']
        result['reason'] = 'Original run'
        other = self.ws.inventory(self.root / 'scope.yaml')
        self.ws.extract(other)
        self.ws.plan(other)
        with self.assertRaisesRegex(AuditError, 'fingerprint'):
            self.ws.ingest(other, result)

    def test_global_review_cannot_omit_fragments_or_groups(self):
        self.complete_ready_audit()
        packet = self.packet('group')
        result = packet['template']
        result['reason'] = 'Incomplete review'
        result['fragment_ids_reviewed'] = []
        with self.assertRaises(AuditError):
            self.ws.ingest(self.run, result)

    def test_merge_cycle_is_rejected(self):
        result = self.packet()['template']
        result['reason'] = 'Read'
        item = {'title': 'First', 'check_ids': ['DOC-03'], 'category': 'correctness', 'severity': 'low',
                'impact': 'Fixture', 'recommendation': 'Fixture', 'evidence': [self.reference()]}
        result['findings'] = [item, {**item, 'title': 'Second'}]
        self.ws.ingest(self.run, result)
        from doc_audit.workflow import tasks
        queue = [t for t in tasks(*self.ws.load(self.run)) if t['kind'] == 'verify']
        first = self.packet(task=queue[0]['id'])['template']
        first.update(reason='Merge', decision='merge', evidence=[self.reference()], merge_into=queue[1]['candidate_id'])
        self.ws.ingest(self.run, first)
        second = self.packet(task=queue[1]['id'])['template']
        second.update(reason='Cycle', decision='merge', evidence=[self.reference()], merge_into=queue[0]['candidate_id'])
        with self.assertRaisesRegex(AuditError, 'cycle'):
            self.ws.ingest(self.run, second)

    def test_all_pending_is_not_a_completed_document_review(self):
        chunk = self.packet()['template']
        chunk['reason'] = 'Read'
        self.ws.ingest(self.run, chunk)
        summary = self.packet()['template']
        summary['reason'] = 'No decisions'
        for row in summary['checks']:
            row['reason'] = 'Not evaluated'
        with self.assertRaisesRegex(AuditError, 'No evaluated'):
            self.ws.ingest(self.run, summary)
