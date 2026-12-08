"""Structural extraction and deliberately conservative duplicate candidates."""
from collections import defaultdict
from html.parser import HTMLParser
import posixpath
import re
from html import unescape
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

from .storage import fingerprint

PREP = re.compile(r'(?<![\w-])(?:\\?cp|mkdir|mv|sed|find|printf|touch|install)\b|\.bak\b|keep_soc_info\.py')
BUSINESS = re.compile(r'\b(?:msopgen|mssanitizer|msdebug|msopprof|msopst|cmake|make|ninja|pip|docker)\b|(?:bash\s+[^\n]*build\.sh)|\.run\b|python3?\s+[^\n ]+\.py')
CONTEXT = re.compile(r'(?<![\w-])(?:cd|source|export|chmod)\b|^\s*\.\s+', re.M)
NARRATIVE = re.compile(r'复制|拷贝|创建|修改|编辑|备份|恢复|环境变量|查找|\b(?:copy|prepare|create|modify|edit|backup|restore|export)\b', re.I)
SHELL = {'bash', 'sh', 'shell', 'zsh', ''}
ASSETS = {'python', 'py', 'json', 'cpp', 'c++', 'c', 'cmake', 'ini', 'yaml', 'toml'}


class HtmlLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if value and ((tag == 'a' and key == 'href') or (tag in ('img', 'source') and key == 'src')):
                self.links.append(value)


def role(content, language):
    if language not in SHELL:
        return 'asset' if language in ASSETS else 'output_or_unknown'
    # These are hints, not semantic verdicts. Never discard raw native calls.
    prepare = bool(PREP.search(content))
    business = bool(BUSINESS.search(content)) and 'keep_soc_info.py' not in content
    if prepare and business:
        return 'mixed'
    if business:
        return 'business'
    if re.search(r'\bsudo\b|/proc/|systemctl', content):
        return 'system'
    if prepare:
        return 'prepare'
    if CONTEXT.search(content):
        return 'context'
    return 'unclassified'


def evidence(doc, lines, start, end):
    return {'doc_id': doc['id'], 'commit': doc['commit'], 'path': doc['path'], 'sha256': doc['sha256'],
            'start': start, 'end': end, 'quote': '\n'.join(lines[start - 1:end])}


def fragment(doc, lines, start, end, kind, content, language=''):
    ref = evidence(doc, lines, start, end)
    return {'id': 'P-' + fingerprint([doc['id'], start, end, kind, content])[:20], 'kind': kind,
            'role_hint': role(content, language) if kind != 'narrative' else 'narrative_candidate',
            'language': language, 'content': content, 'evidence': ref}


def link_status(target, doc, tree, in_scope_paths):
    try:
        parsed = urlsplit(target)
    except ValueError:
        return {'status': 'malformed_reference_candidate', 'reason': 'URL parser could not interpret this target; verify context'}
    if parsed.scheme in ('http', 'https') or target.startswith('//'):
        return {'status': 'pending_network', 'reason': 'External link not fetched; no validity verdict'}
    if parsed.scheme:
        return {'status': 'unresolved_scheme', 'reason': 'Not a Git-relative file reference'}
    if not parsed.path:
        return {'status': 'pending_anchor', 'reason': 'Renderer-specific anchor requires verification'}
    if doc.get('source_kind') == 'local-file':
        return {'status': 'pending_local_reference', 'reason': 'Standalone input does not freeze referenced files'}
    path = unquote(parsed.path)
    if any(char in path for char in ('$', '~', '{', '}', '<', '>')) or path.startswith('/') or '\\' in path:
        return {'status': 'dynamic_or_absolute', 'reason': 'Cannot infer a runtime or variable path from Git'}
    name = posixpath.normpath(posixpath.join(posixpath.dirname(doc['path']), path))
    if name == '..' or name.startswith('../'):
        return {'status': 'outside_repository', 'reason': 'Reference escapes the repository; not followed'}
    item = tree.get(name)
    directory = any(p.startswith(name.rstrip('/') + '/') for p in tree)
    if item and item['mode'] == '120000':
        return {'status': 'unresolved_symlink', 'target_path': name, 'reason': 'Git link is not followed'}
    if item or directory:
        return {'status': 'exists_pending_anchor' if parsed.fragment else 'exists', 'target_path': name,
                'target_in_scope': name in in_scope_paths, 'reason': 'Git existence only, not content/anchor validity'}
    return {'status': 'missing_candidate', 'target_path': name,
            'reason': 'Not in frozen Git tree; verify generation/runtime context before calling it a defect'}


def extract_document(doc, text, tree, in_scope_paths):
    lines = text.splitlines()
    tokens = MarkdownIt('commonmark', {'html': True}).enable('table').parse(text)
    blocks, headings, links, fragments = [], [], [], []
    heading_level = None
    for token in tokens:
        if token.type == 'heading_open':
            heading_level = token.tag
        if token.type == 'inline' and token.map:
            start, end = token.map[0] + 1, token.map[1]
            if heading_level:
                headings.append({'start': start, 'end': end, 'level': heading_level, 'title': token.content})
                heading_level = None
            elif NARRATIVE.search(token.content):
                fragments.append(fragment(doc, lines, start, end, 'narrative', token.content))
            for child in token.children or []:
                if child.type in ('link_open', 'image'):
                    target = child.attrGet('href') if child.type == 'link_open' else child.attrGet('src')
                    if target:
                        links.append({'target': target, 'start': start, 'end': end,
                                      **link_status(target, doc, tree, in_scope_paths)})
                elif child.type == 'code_inline' and (PREP.search(child.content) or CONTEXT.search(child.content)
                                                      or BUSINESS.search(child.content)):
                    fragments.append(fragment(doc, lines, start, end, 'inline', child.content))
                elif child.type == 'html_inline':
                    parser = HtmlLinks()
                    parser.feed(child.content)
                    links.extend({'target': target, 'start': start, 'end': end,
                                  **link_status(target, doc, tree, in_scope_paths)} for target in parser.links)
        if token.type in ('fence', 'code_block') and token.map:
            start, end = token.map[0] + 1, token.map[1]
            language = token.info.strip().split()[0].lower() if token.info.strip() else ''
            item = fragment(doc, lines, start, end, 'code', token.content, language)
            blocks.append({**item, 'start': start, 'end': end})
            fragments.append(item)
        elif token.type == 'html_block' and token.map:
            parser = HtmlLinks()
            parser.feed(token.content)
            start, end = token.map[0] + 1, token.map[1]
            links.extend({'target': target, 'start': start, 'end': end,
                          **link_status(target, doc, tree, in_scope_paths)} for target in parser.links)
    # Remove structural duplicates; repeated inline commands in one paragraph keep the first hint.
    unique = {f['id']: f for f in fragments}
    # Markdown parsers do not emit links for URLs inside shell examples or bare text.
    # Keep these as unresolved URL candidates, not as proof of target validity.
    for number, line in enumerate(lines, 1):
        for match in re.finditer(r'https?://[^\s<>"\'`]+', line):
            target = unescape(match.group().rstrip('.,;，。)]'))
            if not any(link['target'] == target and link['start'] <= number <= link['end'] for link in links):
                links.append({'target': target, 'start': number, 'end': number, 'syntax': 'bare_or_code_candidate',
                              **link_status(target, doc, tree, in_scope_paths)})
    return {'doc_id': doc['id'], 'headings': headings, 'blocks': blocks, 'links': links,
            'fragments': list(unique.values()), 'status': 'extracted'}


def parameter_signature(content):
    replacements = {}
    def substitute(match):
        value = match.group()
        if value not in replacements:
            replacements[value] = '<PATH_{}>'.format(len(replacements) + 1)
        return replacements[value]
    lines = []
    for line in content.replace('\r\n', '\n').splitlines():
        # Quoted strings, substitutions, heredocs and sed expressions need semantic review.
        if not any(char in line for char in ('"', "'", '`', '$', '<', '>')) and re.match(r'\s*(?:mkdir|\\?cp|mv|find)\b', line):
            line = re.sub(r'(?<!\S)(?:~?/|\./|\.\./|[A-Za-z]:[/\\])[^\s;|&()]+', substitute, line)
        lines.append(line)
    return '\n'.join(lines).strip('\n'), replacements


def duplicate_candidates(fragments):
    pools = {'exact': defaultdict(list), 'parameterized': defaultdict(list)}
    for item in fragments:
        if item['role_hint'] not in ('prepare', 'mixed', 'asset', 'narrative_candidate'):
            continue
        raw = item['content'].replace('\r\n', '\n').strip('\n')
        if not raw.strip():
            continue
        pools['exact'][(item['kind'], raw)].append(item)
        signature, substitutions = parameter_signature(raw)
        if substitutions:
            pools['parameterized'][(item['kind'], signature)].append(item)
    groups = []
    for kind, pool in pools.items():
        for (_, signature), members in pool.items():
            if len(members) < 2:
                continue
            if kind == 'parameterized' and len({m['content'] for m in members}) < 2:
                continue
            ids = sorted(m['id'] for m in members)
            groups.append({'id': 'G-' + fingerprint([kind, ids])[:20], 'kind': kind, 'members': ids,
                           'signature': signature, 'status': 'candidate', 'disposition': None,
                           'warning': 'Similarity is not a defect; verify language/version/permissions/native calls'})
    return sorted(groups, key=lambda group: group['id'])


def chunks(document, extracted, max_lines):
    count = document['lines']
    if count == 0:
        return [(0, 0)]
    result, start = [], 1
    while start <= count:
        end = min(count, start + max_lines - 1)
        for block in extracted['blocks']:
            if block['start'] <= end < block['end']:
                end = block['start'] - 1 if block['start'] > start else block['end']
                break
        headings = [h['start'] - 1 for h in extracted['headings'] if start < h['start'] <= end]
        if headings and end != count and headings[-1] - start >= max_lines // 2:
            end = headings[-1]
        result.append((start, end))
        start = end + 1
    return result
