import re
from pathlib import PurePosixPath
import yaml

from .storage import AuditError, identifier, parse_json, safe_path

RESOURCE_FILES = ('policy.md', 'baseline/baseline-v1.1.md', 'baseline/checks-v1.1.json',
                  'prompts/inventory.md', 'prompts/document-audit.md', 'prompts/duplicate-audit.md',
                  'prompts/verification.md', 'prompts/report.md', 'calibration/cases.json')


class UniqueLoader(yaml.SafeLoader):
    pass


def unique_mapping(loader, node, deep=False):
    pairs = loader.construct_pairs(node, deep=deep)
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise AuditError('Scope YAML contains duplicate/non-string keys')
        result[key] = value
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def load_scope(path):
    try:
        value = yaml.load(safe_path(path).read_text(encoding='utf-8'), Loader=UniqueLoader)
    except (yaml.YAMLError, UnicodeError) as error:
        raise AuditError('Invalid scope YAML: ' + str(error)) from error
    keys = {'schema', 'name', 'strategy', 'include_prefixes', 'chunk_lines', 'repos'}
    if not isinstance(value, dict) or set(value) != keys or type(value['schema']) is not int or value['schema'] != 1:
        raise AuditError('Scope schema/keys are invalid')
    identifier(value['name'])
    if value['strategy'] != 'independent-head':
        raise AuditError('Only explicit independent-head is supported')
    if type(value['chunk_lines']) is not int or not 20 <= value['chunk_lines'] <= 2000:
        raise AuditError('chunk_lines must be 20..2000')
    prefixes = value['include_prefixes']
    if (not isinstance(prefixes, list) or not prefixes or not all(isinstance(p, str) for p in prefixes)
            or len(set(prefixes)) != len(prefixes)):
        raise AuditError('Scope requires distinct include_prefixes')
    for prefix in prefixes:
        if (not isinstance(prefix, str) or not prefix.endswith('/') or '\\' in prefix
                or PurePosixPath(prefix).is_absolute() or '..' in PurePosixPath(prefix).parts):
            raise AuditError('Invalid scope prefix')
    if not isinstance(value['repos'], list) or not value['repos']:
        raise AuditError('Scope has no repositories')
    names, paths = set(), set()
    for repo in value['repos']:
        if not isinstance(repo, dict) or set(repo) != {'id', 'path'}:
            raise AuditError('Repository requires only id and path')
        if not isinstance(repo['path'], str):
            raise AuditError('Repository path must be a string')
        name, path = identifier(repo['id']), str(safe_path(repo['path']))
        if name in names or path.casefold() in paths:
            raise AuditError('Duplicate repository id or path')
        names.add(name)
        paths.add(path.casefold())
        repo['path'] = path
    return value


def load_baseline(root):
    data = parse_json((root / 'baseline/checks-v1.1.json').read_bytes())
    text = (root / 'baseline/baseline-v1.1.md').read_text(encoding='utf-8')
    matches = re.findall(r'\*\*(DOC-\d{2})［([MCO])］([^*]+)\*\*：([^\n]+)', text)
    rows = [{'id': i, 'level': grade, 'title': title, 'description': body} for i, grade, title, body in matches]
    expected = ['DOC-{:02}'.format(i) for i in range(1, 41)]
    if (not isinstance(data, dict) or set(data) != {'version', 'checks'}
            or data.get('version') != '1.1' or [r['id'] for r in rows] != expected
            or data.get('checks') != [{k: r[k] for k in ('id', 'level', 'title')} for r in rows]):
        raise AuditError('Human and machine baselines must agree on all 40 IDs, levels and titles')
    return rows
