import unittest

from doc_audit.markdown import chunks, duplicate_candidates, extract_document, fragment, role
from doc_audit.storage import digest


def extract(text):
    doc = {'id': 'doc', 'path': 'docs/zh/quick_start/a.md', 'repo': 'repo', 'commit': 'fixed',
           'sha256': digest(text.encode()), 'lines': len(text.splitlines())}
    tree = {'docs/zh/user_guide/x.md': {'mode': '100644'}, 'docs/zh/quick_start/yes.png': {'mode': '100644'}}
    return doc, extract_document(doc, text, tree, {doc['path']})


class MarkdownTests(unittest.TestCase):
    def test_blocks_headings_inline_html_and_reference_links(self):
        text = ('# Heading\n\n准备 `mkdir /work` 和 `cp /a /b`。\n\n```bash\nmkdir /work\ncp /a /b\n```\n\n'
                '[outside](../user_guide/x.md)\n\n[web][ref]\n\n[ref]: https://example.invalid/x\n\n'
                '<a href="https://example.invalid/install">HTML</a>\n\n![img](yes.png)\n')
        doc, data = extract(text)
        self.assertEqual(data['headings'][0]['start'], 1)
        block = data['blocks'][0]
        self.assertEqual((block['start'], block['end']), (5, 8))
        self.assertEqual(block['evidence']['quote'], '\n'.join(text.splitlines()[4:8]))
        self.assertEqual(sum(f['kind'] == 'inline' for f in data['fragments']), 2)
        local = next(link for link in data['links'] if link['target'].startswith('../'))
        self.assertEqual(local['status'], 'exists')
        self.assertFalse(local['target_in_scope'])
        # Reference usage, its raw URL definition, and the HTML link are physical references.
        self.assertEqual(sum(l['status'] == 'pending_network' for l in data['links']), 3)
        self.assertEqual(next(l for l in data['links'] if l['target'] == 'yes.png')['status'], 'exists')

    def test_dynamic_paths_anchors_and_missing_are_not_definite_defects(self):
        _, data = extract('[var](${ROOT}/a)\n\n[anchor](#hello)\n\n[file](missing.json)\n')
        self.assertEqual([link['status'] for link in data['links']],
                         ['dynamic_or_absolute', 'pending_anchor', 'missing_candidate'])

    def test_nested_fence_indented_code_and_long_units_not_cut(self):
        text = '# Title\n\n' + '```bash\n' + 'mkdir /a\n' * 80 + '```\n\n## FAQ\n\n    cp /a /b\n'
        doc, data = extract(text)
        units = chunks(doc, data, 20)
        expanded = [line for start, end in units for line in range(start, end + 1)]
        self.assertEqual(expanded, list(range(1, doc['lines'] + 1)))
        for start, end in units:
            for block in data['blocks']:
                self.assertFalse(block['start'] <= end < block['end'])

    def test_conservative_roles_and_duplicates(self):
        self.assertEqual(role('msopprof simulator --output x app', 'bash'), 'business')
        self.assertEqual(role('source set_env.sh', 'bash'), 'context')
        self.assertEqual(role('echo result', 'text'), 'output_or_unknown')
        a, first = extract('```bash\nmkdir /work/a\ncp /src/a.json /work/a\n```\n')
        b, second = extract('```bash\nmkdir /other/b\ncp /src/b.json /other/b\n```\n')
        second['fragments'][0]['id'] += '-other'
        groups = duplicate_candidates(first['fragments'] + second['fragments'])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]['kind'], 'parameterized')
        self.assertEqual(groups[0]['status'], 'candidate')

    def test_overwrite_flags_are_not_erased_and_quotes_are_preserved(self):
        _, a = extract('```bash\ncp -f /a /b\n```')
        _, b = extract('```bash\ncp -n /c /d\n```')
        self.assertEqual(duplicate_candidates(a['fragments'] + b['fragments']), [])
        _, a = extract('```bash\ncp "a b" /target\n```')
        self.assertIn('"a b"', a['fragments'][0]['content'])

    def test_repeated_native_calls_are_not_automatic_preparation_groups(self):
        _, a = extract('```bash\nmsopprof simulator app\n```')
        _, b = extract('```bash\nmsopprof simulator app\n```')
        b['fragments'][0]['id'] += '-other'
        self.assertEqual(duplicate_candidates(a['fragments'] + b['fragments']), [])

    def test_empty_document_range(self):
        doc, data = extract('')
        self.assertEqual(chunks(doc, data, 20), [(0, 0)])

    def test_urls_in_shell_and_bare_text_are_not_missed_or_fetched(self):
        _, data = extract('```bash\ncurl https://example.invalid/package.tar.gz\n```\n\nhttps://example.invalid/guide\n')
        self.assertEqual(len(data['links']), 2)
        self.assertTrue(all(link['status'] == 'pending_network' for link in data['links']))
        _, malformed = extract('无法确认的地址：http://[broken\n')
        self.assertEqual(malformed['status'], 'extracted')
        self.assertEqual(malformed['links'][0]['status'], 'malformed_reference_candidate')
