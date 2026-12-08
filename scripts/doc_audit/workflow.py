"""Deterministic task DAG and strict, evidence-backed result contracts."""
from collections import Counter

from .markdown import chunks, fragment
from .storage import AuditError, fingerprint

DISPOSITIONS = {'retain', 'reuse', 'shared_asset', 'helper', 'separate', 'pending'}
STATUSES = {'pass', 'fail', 'na', 'pending'}


def findings(results):
    output = []
    for task_id, record in sorted(results.items()):
        result = record['result']
        if result['status'] != 'completed':
            continue
        for index, item in enumerate(result.get('findings', [])):
            output.append({**item, 'id': 'F-' + fingerprint([task_id, index, item])[:20], 'origin_task': task_id})
    return output


def all_fragments(state):
    items = {f['id']: f for d in state['extractions'].values() for f in d['fragments']}
    for record in state['results'].values():
        result = record['result']
        if result['status'] == 'completed':
            for item in record.get('prepared_fragments', []):
                items[item['id']] = item
    return list(items.values())


def tasks(manifest, state):
    result = []
    docs = {d['id']: d for d in manifest['documents']}
    if not state['planned']:
        return result

    def add(item):
        item['input_digest'] = fingerprint([manifest['input_digest'], item,
                                            [state['results'].get(dep, {}).get('digest') for dep in item['deps']]])
        record = state['results'].get(item['id'])
        item['status'] = record['result']['status'] if record else 'pending'
        item['ready'] = all(state['results'].get(dep, {}).get('result', {}).get('status') == 'completed'
                            for dep in item['deps'])
        result.append(item)

    for doc in manifest['documents']:
        extracted = state['extractions'].get(doc['id'])
        if not extracted:
            continue
        dependencies = []
        for start, end in chunks(doc, extracted, manifest['scope']['chunk_lines']):
            task_id = 'A-' + fingerprint([doc['id'], start, end])[:20]
            add({'id': task_id, 'stage': 'audit', 'kind': 'chunk', 'doc_id': doc['id'],
                 'start': start, 'end': end, 'oversized': end - start + 1 > manifest['scope']['chunk_lines'], 'deps': []})
            dependencies.append(task_id)
        add({'id': 'D-' + fingerprint(doc['id'])[:20], 'stage': 'audit', 'kind': 'document',
             'doc_id': doc['id'], 'start': 1 if doc['lines'] else 0, 'end': doc['lines'], 'deps': dependencies})
    document_tasks = [t['id'] for t in result if t['kind'] == 'document']
    # The group stage cannot hide blocked/unextracted documents behind missing tasks.
    if len(document_tasks) == len(docs) and all(r['status'] == 'ready' for r in manifest['repos']):
        add({'id': 'G-global', 'stage': 'group', 'kind': 'group', 'deps': document_tasks})
    for candidate in findings(state['results']):
        add({'id': 'V-' + candidate['id'][2:], 'stage': 'verify', 'kind': 'verify',
             'candidate_id': candidate['id'], 'deps': [candidate['origin_task']]})
    return result


def check_evidence(value, documents, texts):
    required = {'doc_id', 'commit', 'path', 'sha256', 'start', 'end', 'quote'}
    if not isinstance(value, dict) or set(value) != required:
        raise AuditError('Evidence must include exactly doc_id, commit, path, sha256, start, end, quote')
    doc = documents.get(value['doc_id'])
    if not doc or doc['status'] != 'ready':
        raise AuditError('Evidence references an unknown/blocked document')
    for name in ('commit', 'path', 'sha256'):
        if value[name] != doc[name]:
            raise AuditError('Evidence source/version mismatch: ' + name)
    start, end = value['start'], value['end']
    if type(start) is not int or type(end) is not int or not 1 <= start <= end <= doc['lines']:
        raise AuditError('Evidence line range is invalid')
    expected = '\n'.join(texts[doc['id']].splitlines()[start - 1:end])
    if not isinstance(value['quote'], str) or value['quote'] != expected or not expected.strip():
        raise AuditError('Evidence quote does not match the exact frozen lines')


def nonempty(value, name):
    if not isinstance(value, str) or not value.strip():
        raise AuditError(name + ' requires a nonempty explanation')


def validate_result(result, task, manifest, state, texts, baseline):
    docs = {d['id']: d for d in manifest['documents']}
    checks = {c['id']: c for c in baseline}
    common = {'task_id', 'input_digest', 'status', 'reason'}
    fields = {'chunk': {'read_ranges', 'findings', 'fragments'},
              'document': {'read_ranges', 'checks', 'findings', 'fragments'},
              'group': {'group_decisions', 'fragment_ids_reviewed', 'new_groups', 'findings'},
              'verify': {'decision', 'evidence', 'merge_into'}}
    if not isinstance(result, dict) or not common.issubset(result):
        raise AuditError('Missing result envelope')
    if result['task_id'] != task['id'] or result['input_digest'] != task['input_digest']:
        raise AuditError('Result task or input fingerprint is stale/unknown')
    if not task['ready']:
        raise AuditError('Task dependencies are not completed')
    if result['status'] not in ('completed', 'blocked'):
        raise AuditError('Result status must be completed or blocked')
    nonempty(result['reason'], 'Result reason')
    expected_keys = common if result['status'] == 'blocked' else common | fields[task['kind']]
    if set(result) != expected_keys:
        raise AuditError('Result fields do not match its stage contract: ' + ', '.join(sorted(expected_keys)))
    if result['status'] == 'blocked':
        return result

    def refs(items, require=False):
        if not isinstance(items, list) or (require and not items):
            raise AuditError('Evidence must be a list; applicable claims require evidence')
        for item in items:
            check_evidence(item, docs, texts)

    if task['kind'] in ('chunk', 'document'):
        expected = [{'doc_id': task['doc_id'], 'start': task['start'], 'end': task['end']}]
        if result['read_ranges'] != expected:
            raise AuditError('Declared reading range does not cover the assigned unit')
        if not isinstance(result['fragments'], list):
            raise AuditError('fragments must be a list')
        prepared = []
        for item in result['fragments']:
            if not isinstance(item, dict) or set(item) != {'evidence', 'intent', 'role_hint'}:
                raise AuditError('Agent fragment requires evidence, intent, role_hint')
            check_evidence(item['evidence'], docs, texts)
            nonempty(item['intent'], 'Preparation intent')
            if item['role_hint'] not in ('prepare', 'business', 'context', 'system', 'asset', 'mixed', 'unclassified'):
                raise AuditError('Unknown fragment role')
            ref = item['evidence']
            entry = fragment(docs[ref['doc_id']], texts[ref['doc_id']].splitlines(), ref['start'], ref['end'],
                             'agent', ref['quote'])
            prepared.append({**entry, 'intent': item['intent'], 'role_hint': item['role_hint']})
        # Store enriched fragments separately; the original submitted result remains unchanged.
        result = {**result, '_prepared_fragments': prepared}
    if task['kind'] in ('chunk', 'document', 'group'):
        if not isinstance(result['findings'], list):
            raise AuditError('findings must be a list')
        for item in result['findings']:
            keys = {'title', 'check_ids', 'category', 'severity', 'impact', 'recommendation', 'evidence'}
            if not isinstance(item, dict) or not keys <= set(item) <= keys | {'description', 'example'}:
                raise AuditError('Finding fields are incomplete or unknown')
            for field in ('title', 'impact', 'recommendation'):
                nonempty(item[field], 'Finding ' + field)
            for field in ('description', 'example'):
                if field in item:
                    nonempty(item[field], 'Finding ' + field)
            if (not isinstance(item['check_ids'], list) or not item['check_ids']
                    or any(cid not in checks for cid in item['check_ids'])):
                raise AuditError('Finding references an unknown check')
            if item['category'] not in ('correctness', 'safety', 'consistency', 'duplication', 'optimization'):
                raise AuditError('Unknown finding category')
            if item['severity'] not in ('high', 'medium', 'low', 'info'):
                raise AuditError('Unknown finding severity')
            if all(checks[cid]['level'] == 'O' for cid in item['check_ids']) and (
                    item['category'] != 'optimization' or item['severity'] not in ('low', 'info')):
                raise AuditError('An optimization-only check cannot automatically become a functional defect')
            refs(item['evidence'], True)
            if task['kind'] in ('chunk', 'document') and not any(
                    e['doc_id'] == task['doc_id'] and task['start'] <= e['start'] <= e['end'] <= task['end']
                    for e in item['evidence']):
                raise AuditError('Finding needs evidence from the assigned reading range')
    if task['kind'] == 'document':
        rows = result['checks']
        if (not isinstance(rows, list) or len(rows) != 40 or any(not isinstance(r, dict) for r in rows)
                or {r.get('id') for r in rows} != set(checks)):
            raise AuditError('Document summary must contain all 40 distinct checks')
        inherited = [f for f in findings(state['results']) if f['origin_task'] in task['deps']]
        failed = {cid for f in result['findings'] + inherited for cid in f['check_ids']}
        if all(row.get('status') == 'na' for row in rows):
            raise AuditError('An entire document cannot be marked N/A')
        if not any(row.get('status') in ('pass', 'fail') for row in rows):
            raise AuditError('No evaluated checks; submit a blocked result instead of pretending review completion')
        for row in rows:
            if set(row) != {'id', 'status', 'reason', 'evidence'} or row['status'] not in STATUSES:
                raise AuditError('Invalid check result')
            nonempty(row['reason'], row['id'])
            refs(row['evidence'], row['status'] in ('pass', 'fail'))
            if row['status'] in ('pass', 'fail') and not any(e['doc_id'] == task['doc_id'] for e in row['evidence']):
                raise AuditError('An applicable check needs evidence from the assigned document')
            if row['status'] == 'fail' and row['id'] not in failed:
                raise AuditError('Every failed check must have a candidate finding')
    if task['kind'] == 'group':
        known = {g['id'] for g in state['groups']}
        decisions = result['group_decisions']
        if not isinstance(decisions, list) or len(decisions) != len(known) or {d.get('id') for d in decisions} != known:
            raise AuditError('Every static duplicate candidate needs exactly one disposition')
        ids = [f['id'] for f in all_fragments(state)]
        if not isinstance(result['fragment_ids_reviewed'], list) or sorted(result['fragment_ids_reviewed']) != sorted(ids):
            raise AuditError('Global semantic review must account for all known preparation fragments')
        for decision in decisions:
            if set(decision) != {'id', 'disposition', 'reason'} or decision['disposition'] not in DISPOSITIONS:
                raise AuditError('Invalid duplicate disposition')
            nonempty(decision['reason'], 'Duplicate disposition')
        if not isinstance(result['new_groups'], list):
            raise AuditError('new_groups must be a list')
        for group in result['new_groups']:
            if (not isinstance(group, dict) or set(group) != {'kind', 'members', 'disposition', 'reason'}
                    or group['kind'] not in ('semantic', 'exact', 'parameterized')
                    or group['disposition'] not in DISPOSITIONS):
                raise AuditError('Invalid additional semantic group')
            nonempty(group['reason'], 'Semantic group')
            refs(group['members'], True)
            if len({fingerprint(e) for e in group['members']}) < 2:
                raise AuditError('A duplicate group needs at least two distinct source locations')
    if task['kind'] == 'verify':
        if result['decision'] not in ('confirm', 'reject', 'merge', 'pending'):
            raise AuditError('Unknown verification decision')
        refs(result['evidence'], result['decision'] != 'pending')
        known = {f['id'] for f in findings(state['results'])}
        if result['decision'] == 'merge':
            if result['merge_into'] not in known or result['merge_into'] == task['candidate_id']:
                raise AuditError('Merge target must be another existing candidate')
        elif result['merge_into'] is not None:
            raise AuditError('Only merge decisions may specify merge_into')
    return result


def result_template(task, baseline, manifest, state):
    result = {'task_id': task['id'], 'input_digest': task['input_digest'], 'status': 'completed', 'reason': ''}
    if task['kind'] in ('chunk', 'document'):
        result.update(read_ranges=[{'doc_id': task['doc_id'], 'start': task['start'], 'end': task['end']}],
                      findings=[], fragments=[])
    if task['kind'] == 'document':
        result['checks'] = [{'id': c['id'], 'status': 'pending', 'reason': '', 'evidence': []} for c in baseline]
    if task['kind'] == 'group':
        result.update(group_decisions=[{'id': g['id'], 'disposition': 'pending', 'reason': ''} for g in state['groups']],
                      fragment_ids_reviewed=[f['id'] for f in all_fragments(state)], new_groups=[], findings=[])
    if task['kind'] == 'verify':
        result.update(decision='pending', merge_into=None, evidence=[])
    return result


def coverage(manifest, state):
    queue = tasks(manifest, state)
    results = state['results']
    candidates = findings(results)
    decisions = {t['candidate_id']: results[t['id']]['result'] for t in queue
                 if t['kind'] == 'verify' and t['status'] == 'completed'}
    merged = {key: r['merge_into'] for key, r in decisions.items() if r['decision'] == 'merge'}
    for start in merged:
        seen, current = set(), start
        while current in merged:
            if current in seen:
                raise AuditError('Verification merge graph contains a cycle')
            seen.add(current)
            current = merged[current]
    checks = Counter()
    for task in queue:
        if task['kind'] == 'document' and task['status'] == 'completed':
            checks.update(row['status'] for row in results[task['id']]['result']['checks'])
    ready_docs = [d for d in manifest['documents'] if d['status'] == 'ready']
    blocked_repos = [r['id'] for r in manifest['repos'] if r['status'] != 'ready']
    pending = [t['id'] for t in queue if t['status'] != 'completed']
    gaps = []
    if blocked_repos:
        gaps.append('Blocked repositories: ' + ', '.join(blocked_repos))
    for repo in manifest['repos']:
        if not any(d['repo'] == repo['id'] for d in manifest['documents']):
            gaps.append('No matched documents for configured repository: ' + repo['id'])
    if not manifest['documents']:
        gaps.append('No in-scope documents; empty input is not complete')
    if len(ready_docs) != len(manifest['documents']):
        gaps.append('Some documents could not be frozen')
    if len(state['extractions']) != len(manifest['documents']):
        gaps.append('Extraction does not cover every document')
    if not state['planned']:
        gaps.append('Task planning is not complete')
    if not any(t['kind'] == 'group' for t in queue):
        gaps.append('Global duplicate review is not available/completed')
    if pending:
        gaps.append('{} tasks remain pending/blocked'.format(len(pending)))
    limits = []
    external = sum(link['status'] == 'pending_network' for e in state['extractions'].values() for link in e['links'])
    unresolved_links = sum(link['status'] not in ('exists',) for e in state['extractions'].values() for link in e['links'])
    if unresolved_links:
        limits.append('{} references still need contextual/network/anchor verification; no automatic validity verdict'.format(unresolved_links))
    if checks['pending']:
        limits.append('{} document checks are pending'.format(checks['pending']))
    if any(r['decision'] == 'pending' for r in decisions.values()):
        limits.append('Some candidate findings remain unverified')
    group = results.get('G-global', {}).get('result', {})
    group_rows = group.get('group_decisions', []) + group.get('new_groups', [])
    if any(d['disposition'] == 'pending' for d in group_rows):
        limits.append('Some duplicate dispositions are pending')
    summaries = sum(t['kind'] == 'document' and t['status'] == 'completed' for t in queue)
    complete = not gaps
    return {'complete': complete, 'verification_complete': complete and not limits,
            'repos': len(manifest['repos']), 'blocked_repos': blocked_repos,
            'documents': len(manifest['documents']), 'snapshots': len(ready_docs),
            'extracted_documents': len(state['extractions']), 'reviewed_documents': summaries,
            'expected_check_results': 40 * len(manifest['documents']), 'check_results': dict(checks),
            'tasks': len(queue), 'completed_tasks': sum(t['status'] == 'completed' for t in queue),
            'pending_tasks': pending, 'static_duplicate_groups': len(state['groups']),
            'additional_semantic_groups': len(group.get('new_groups', [])),
            'group_dispositions': dict(Counter(row['disposition'] for row in group_rows)),
            'fragments': len(all_fragments(state)), 'candidates': len(candidates),
            'confirmed_findings': [f for f in candidates if decisions.get(f['id'], {}).get('decision') == 'confirm'],
            'review_decisions': dict(Counter(r['decision'] for r in decisions.values())),
            'external_links_not_fetched': external, 'gaps': gaps, 'limitations': limits,
            'extraction_errors': state['extraction_errors']}
