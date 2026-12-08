"""Render HTML and Excel from the same checked audit ledger."""
from html import escape
from io import BytesIO

from xlsxwriter import Workbook

from .storage import write_bytes
from .workflow import findings, tasks


def export(directory, manifest, state, summary):
    queue = tasks(manifest, state)
    decisions = {t['candidate_id']: state['results'].get(t['id'], {}).get('result', {}).get('decision', 'unreviewed')
                 for t in queue if t['kind'] == 'verify'}
    reviews = {t['doc_id']: t['status'] for t in queue if t['kind'] == 'document'}
    heading = '只读审查流程完成' if summary['complete'] else '阶段报告：语义审查尚未完成'
    notes = '；'.join(summary['gaps'] + summary['limitations']) or '无已记录的覆盖缺口'
    issues, evidence, articles = [], [], []
    for item in findings(state['results']):
        key = item['id']
        status = decisions.get(key, 'unreviewed')
        description = item.get('description', item['title'])
        example = item.get('example', '审查结果尚未提供改写示例。')
        issues.append((key, status, ', '.join(item['check_ids']), item['title'], description,
                       item['impact'], item['recommendation'], example))
        sources = []
        for ref in item['evidence']:
            evidence.append((key, ref['path'], ref['start'], ref['end'], ref['commit'], ref['quote']))
            sources.append(f'<p>{escape(ref["path"])}:{ref["start"]}–{ref["end"]} · '
                           f'{escape(ref["commit"])}</p><pre>{escape(ref["quote"])}</pre>')
        articles.append(f'<article><h2>{escape(item["title"])}</h2><p>{escape(key)} · {escape(status)}</p>'
                        f'<h3>问题描述</h3><p>{escape(description)}</p><h3>原文片段</h3>{"".join(sources)}'
                        f'<h3>用户影响</h3><p>{escape(item["impact"])}</p>'
                        f'<h3>修改建议</h3><p>{escape(item["recommendation"])}</p><h4>改写示例</h4>'
                        f'<pre>{escape(example)}</pre></article>')
    coverage = [(d['repo'], d['path'], d.get('source_kind', 'git'), d['commit'], d['status'],
                 'extracted' if d['id'] in state['extractions'] else 'pending',
                 reviews.get(d['id'], 'not_planned'), heading) for d in manifest['documents']]
    table = ''.join('<tr>' + ''.join(f'<td>{escape(v)}</td>' for v in row) + '</tr>' for row in coverage)
    content = ''.join(articles) or '<p>尚无审查发现；静态盘点或没有候选不表示全部检查通过。</p>'
    groups = ''.join(f'<li>{escape(g["id"])} · {escape(g["kind"])} · {len(g["members"])} 处</li>' for g in state['groups'])
    page = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>文档命令核查</title><style>
body{{margin:0;background:#f3f0e5;color:#193b35;font:16px/1.65 Georgia,"Microsoft YaHei",serif}}main{{max-width:1050px;margin:auto;padding:clamp(16px,4vw,44px)}}header,article,section{{padding:20px;background:#fffefa;margin-bottom:18px;border-left:4px solid #b98f50}}header{{background:#193b35;color:white}}header a{{color:#ffda97}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#eaece4;padding:12px}}div{{overflow-x:auto}}td,th{{text-align:left;padding:6px;word-break:break-word}}
</style><main><header><h1>文档命令易用性核查</h1><p>{heading} · {len(coverage)} 份文档 · {len(issues)} 条候选</p><a href="report.xlsx" download>下载 Excel</a></header>
<section><h2>范围与限制</h2><p>{escape(notes)}</p><p>静态规则仅提供候选；未执行文档命令或联网验证。</p></section>{content}
<section><h2>文档覆盖</h2><div><table><thead><tr><th>来源</th><th>路径</th><th>来源类型</th><th>提交或 SHA-256</th><th>快照</th><th>提取</th><th>审查</th><th>总体状态</th></tr></thead><tbody>{table}</tbody></table></div></section>
<section><h2>静态重复候选（非缺陷数）</h2><ul>{groups}</ul></section></main></html>'''
    output = BytesIO()
    with Workbook(output, {'in_memory': True}) as book:
        header = book.add_format({'bold': True, 'bg_color': '#193b35', 'font_color': 'white'})
        body = book.add_format({'text_wrap': True, 'valign': 'top'})
        for name, cols, rows in (
            ('问题清单', ('编号', '状态', '检查项', '标题', '问题描述', '用户影响', '修改建议', '改写示例'), issues),
            ('原文证据', ('编号', '路径', '起始行', '结束行', '提交或摘要', '原文'), evidence),
            ('文档覆盖', ('来源', '路径', '来源类型', '提交或摘要', '快照', '提取', '审查', '总体状态'), coverage),
        ):
            sheet = book.add_worksheet(name)
            sheet.freeze_panes(1, 0)
            sheet.autofilter(0, 0, len(rows), len(cols) - 1)
            for c, title in enumerate(cols):
                sheet.set_column(c, c, 42)
                sheet.write_string(0, c, title, header)
            for r, row in enumerate(rows, 1):
                for c, value in enumerate(row):
                    if type(value) is int:
                        sheet.write_number(r, c, value, body)
                    else:
                        if len(value) > 32767:
                            value = value[:32730] + '\n[完整内容见 HTML 报告]'
                        sheet.write_string(r, c, value, body)
    write_bytes(directory / 'report.xlsx', output.getvalue())
    write_bytes(directory / 'report.html', page.encode('utf-8'))
