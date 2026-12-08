"""Reports derive counts from the ledger, never from hand-written agent summaries."""
import re
from .workflow import findings, tasks


def cell(value):
    return str(value).replace('<', '&lt;').replace('>', '&gt;').replace('|', '\\|').replace('\n', ' ')


def render(manifest, state, summary):
    status = '只读审查流程完成（仍有待验证限制）' if summary['complete'] else '阶段报告：全量语义审查未完成'
    if summary['verification_complete']:
        status = '只读审查流程及已声明范围的验证完成'
    lines = ['# 文档命令易用性核查报告', '', '**状态：' + status + '**', '',
             '运行：`' + manifest['run_id'] + '`；策略：`independent-head`。',
             '扫描范围见 manifest.json。不自动联网、不执行文档命令；未修改来源文件。',
             '统计和结果来自固定输入及校验账本；静态提取不等于 Agent 语义审查，扫描完成不等于问题已整改。', '',
             '## 覆盖统计', '', '| 指标 | 数量 |', '| --- | ---: |']
    for label, key in [('仓库', 'repos'), ('纳入文档', 'documents'), ('正文快照', 'snapshots'),
                       ('完成提取的文档', 'extracted_documents'), ('完成40项汇总的文档', 'reviewed_documents'),
                       ('应有检查项结果', 'expected_check_results'), ('任务', 'tasks'), ('已完成任务', 'completed_tasks'),
                       ('准备/资产/上下文片段', 'fragments'), ('静态重复候选组（不是缺陷数）', 'static_duplicate_groups'),
                       ('候选问题', 'candidates'), ('未联网核验的外链引用', 'external_links_not_fetched')]:
        lines.append('| {} | {} |'.format(label, summary[key]))
    lines += ['', '检查项结果：`' + cell(summary['check_results']) + '`。',
              '复核结果：`' + cell(summary['review_decisions']) + '`。', '', '## 来源版本', '',
              '| 仓库 | 观察分支 | 固定提交 | 状态/说明 |', '| --- | --- | --- | --- |']
    for repo in manifest['repos']:
        notes = '; '.join(value for value in [repo['status'], repo.get('reason', ''), *repo.get('warnings', [])] if value)
        lines.append('| {} | {} | {} | {} |'.format(cell(repo['id']), cell(repo.get('branch', '')),
                     cell(repo.get('commit', '')), cell(notes)))
    queue = tasks(manifest, state)
    lines += ['', '## 逐文档进度', '', '| 仓库/路径 | 快照 | 提取 | 40项汇总 |', '| --- | --- | --- | --- |']
    for doc in manifest['documents']:
        done = next((t['status'] for t in queue if t.get('doc_id') == doc['id'] and t['kind'] == 'document'), 'not_planned')
        lines.append('| {} | {} | {} | {} |'.format(cell(doc['repo'] + '/' + doc['path']), doc['status'],
                     'extracted' if doc['id'] in state['extractions'] else 'pending/blocked', done))
    lines += ['', '## 已确认问题', '']
    if not summary['confirmed_findings']:
        lines.append('当前没有已确认问题。这不表示文档没有问题；请结合审查覆盖与未完成任务判断。')
    for finding in summary['confirmed_findings']:
        lines += ['### ' + cell(finding['id'] + ' ' + finding['title']), '',
                  '- 基线：' + ', '.join(finding['check_ids']), '- 类别/严重性：' + finding['category'] + '/' + finding['severity'],
                  '- 影响：' + cell(finding['impact']), '- 建议：' + cell(finding['recommendation'])]
        for ref in finding['evidence']:
            lines.append('- 证据：`{}:{}`–`{}`，提交 `{}`，文档 `{}`。'.format(
                cell(ref['path']), ref['start'], ref['end'], ref['commit'], ref['doc_id']))
            fence = '`' * max(3, 1 + max((len(s) for s in re.findall(r'`+', ref['quote'])), default=0))
            lines.extend(['', fence + 'text', ref['quote'], fence, ''])
        lines.append('')
    lines += ['', '## 候选及复核台账', '', '| 候选 | 标题 | 复核状态 |', '| --- | --- | --- |']
    reviews = {t['candidate_id']: state['results'].get(t['id'], {}).get('result', {})
               for t in queue if t['kind'] == 'verify'}
    for item in findings(state['results']):
        lines.append('| {} | {} | {} |'.format(item['id'], cell(item['title']), reviews.get(item['id'], {}).get('decision', 'pending')))
    lines += ['', '## 未完成与验证限制', '']
    for gap in summary['gaps'] + summary['limitations']:
        lines.append('- ' + cell(gap))
    lines += ['- 不包含 CANN/NPU 设备端到端验收，不将模拟或格式检查当成业务通过。',
              '- 外部链接、锚点及动态路径必须结合上下文另行核验；缺少网络结果不直接算失效。',
              '- 两种语言、不同版本和互斥场景不直接累计节省量。', '', '## 未完成任务', '']
    for task in queue:
        if task['status'] != 'completed':
            lines.append('- `{}`：{}/{}，状态 {}，依赖已满足={}。'.format(
                task['id'], task['stage'], task['kind'], task['status'], task['ready']))
    lines += ['', '## 继续执行', '', '```bash',
              *('python -m doc_audit --output-root /path/to/audit-output ' + command + ' --run ' + manifest['run_id']
                for command in ('next --stage audit', 'next --stage group', 'next --stage verify',
                                'ingest --file result.json', 'validate')), '```', '',
              '完整物理片段和静态组见 preparation-fragments.jsonl、duplicate-groups.jsonl；',
              '完整检查证据、复核理由和修订历史以 state.json 为权威，JSONL 是可重建视图。',
              '排除项见 exclusions.jsonl；不能用排除项或分片缺口降低覆盖分母。', '']
    return '\n'.join(lines)
