"""按 PAPER-WALKS.md 演练纸本走览补录。

使用临时数据库和本机 HTTP，实际演示：
1. 空补录结案页预览 prefix/suffix/loop/marked 等纸单的无解、唯一、多解结论；
2. 保留旧页表单，交错批准经 A 的 loop 与 suffix，再提交旧 prefix、旧 loop-B
   表单，验证 409 与当前结论回显；
3. marked 的两个 K 落点选择与按原走览号查回锚点、完整站序、位置和出处；
4. 另开同发行走览交换两张短单批准次序，后交矛盾单退回；
5. 按 new_map 另存并发行新直达导览，重开服务后按原号查原实录与已批准纸单。

任何业务断言失败以非零状态退出。
"""

import json
import sys
import tempfile
from pathlib import Path

from tests.support import running_gallery


FIXTURE = Path(__file__).resolve().parent / 'samples' / 'paper-walk.json'


def _post_map(browser, document):
    fields = {key: json.dumps(rows, ensure_ascii=False) for key, rows in document.items()}
    page = browser.post('/maps', fields)
    assert page.status == 201, page.body
    return page


def _issue_guide(browser, document, *, start='S', end='T', allowed=''):
    saved = _post_map(browser, document)
    proof_fields = saved.form('/proofs')
    proof_fields.update(start=start, end=end, allowed=allowed)
    proof = browser.post('/proofs', proof_fields)
    assert proof.status == 201, proof.body
    guide = browser.post('/guides', proof.form('/guides'))
    assert guide.status == 201, guide.body
    return guide


def _complete_walk(browser, guide_page, stations=('J', 'K', 'T')):
    walk = browser.post('/walks', guide_page.form('/walks'))
    assert walk.status == 201, walk.body
    walk_id = walk.id_for('walk')
    for ordinal, station in enumerate(stations, start=1):
        response = browser.post(
            f'/walks/{walk_id}/arrivals',
            {'station': station, 'ordinal': str(ordinal)},
        )
        assert response.status == 200, response.body
    return walk_id


def _paper(fixture, name):
    paper = fixture['papers'][name]
    return {
        'from_ordinal': str(paper['from_ordinal']),
        'to_ordinal': str(paper['to_ordinal']),
        'hops': str(paper['hops']),
        'marks': json.dumps(paper['marks']),
        'source': paper['source'],
    }


def _preview(browser, walk_id, fixture, name):
    return browser.post(
        f'/walks/{walk_id}/supplements/preview', _paper(fixture, name)
    )


def _approve_forms(browser_page, walk_id):
    action = f'/walks/{walk_id}/supplements/approve'
    return [fields for form_action, fields in browser_page.forms if form_action == action]


def _instances(page):
    return [node for node in page.elements if node.get('data-kind') == 'instance']


def _approved(page):
    return [node for node in page.elements if node.get('data-kind') == 'supplement']


def run() -> int:
    fixture = json.loads(FIXTURE.read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory(prefix='paper-demo-') as directory:
        database = Path(directory) / 'paper-demo.sqlite3'
        with running_gallery(database) as browser:
            guide = _issue_guide(browser, fixture['map'])
            guide_id = guide.id_for('guide')
            walk_id = _complete_walk(browser, guide)
            print(f'[准备] 走览号 {walk_id}，原发行 {guide_id}，实录 S J K T 已结案')

            loop_page = _preview(browser, walk_id, fixture, 'loop')
            suffix_page = _preview(browser, walk_id, fixture, 'suffix')
            prefix_page = _preview(browser, walk_id, fixture, 'prefix')
            marked_page = _preview(browser, walk_id, fixture, 'marked')
            print('[预览] loop 结论 =', loop_page.by_id['paper-review']['data-result'],
                  '实例数 =', len(_instances(loop_page)))
            print('[预览] suffix 结论 =', suffix_page.by_id['paper-review']['data-result'])
            print('[预览] prefix 结论 =', prefix_page.by_id['paper-review']['data-result'])
            print('[预览] marked 结论 =', marked_page.by_id['paper-review']['data-result'],
                  '实例数 =', len(_instances(marked_page)))
            for name in ('restricted', 'closed'):
                page = _preview(browser, walk_id, fixture, name)
                print(f'[预览] {name} 结论 =', page.by_id['paper-review']['data-result'])
            assert loop_page.by_id['paper-review']['data-result'] == 'multiple'
            assert suffix_page.by_id['paper-review']['data-result'] == 'unique'
            assert prefix_page.by_id['paper-review']['data-result'] == 'unique'
            for name in ('restricted', 'closed'):
                assert _preview(browser, walk_id, fixture, name).by_id[
                    'paper-review'
                ]['data-result'] == 'none'

            via_a, via_b = _approve_forms(loop_page, walk_id)
            assert json.loads(via_a['stations'])[3] == 'A'
            approved = browser.post(
                f'/walks/{walk_id}/supplements/approve', via_a
            )
            assert approved.status == 200
            print('[交错] 先批准 loop 经 A 实例，已批准纸单数 =', len(_approved(approved)))

            approved = browser.post(
                f'/walks/{walk_id}/supplements/approve',
                suffix_page.form(f'/walks/{walk_id}/supplements/approve'),
            )
            assert approved.status == 200
            print('[交错] 再从旧页批准 suffix，已批准纸单数 =', len(_approved(approved)))

            stale_prefix = browser.post(
                f'/walks/{walk_id}/supplements/approve',
                prefix_page.form(f'/walks/{walk_id}/supplements/approve'),
            )
            assert stale_prefix.status == 409
            assert stale_prefix.by_id['paper-review']['data-result'] == 'none'
            print('[交错] 旧 prefix 提交返回 409，当前结论 =',
                  stale_prefix.by_id['paper-review']['data-result'])

            stale_loop_b = browser.post(
                f'/walks/{walk_id}/supplements/approve', via_b
            )
            assert stale_loop_b.status == 409
            assert stale_loop_b.by_id['paper-review']['data-result'] == 'unique'
            remaining = _instances(stale_loop_b)
            assert len(remaining) == 1
            assert json.loads(remaining[0]['data-stations'])[3] == 'A'
            print('[交错] 旧 loop 经 B 提交返回 409，当前唯一实例仍为经 A')

            marked_now = _preview(browser, walk_id, fixture, 'marked')
            options = _approve_forms(marked_now, walk_id)
            k5 = next(
                fields for fields in options
                if json.loads(fields['positions']) == [5]
            )
            approved = browser.post(
                f'/walks/{walk_id}/supplements/approve', k5
            )
            assert approved.status == 200
            print('[抄录] marked 选择下标 5 的 K 并批准，已批准纸单数 =',
                  len(_approved(approved)))

            readback = browser.get(f'/walks/{walk_id}')
            assert readback.walk()['arrivals'] == ['S', 'J', 'K', 'T']
            records = [
                element for element in readback.elements
                if 'data-stations' in element and element.get('data-kind') != 'instance'
            ]
            print('[查号] 原走览号', walk_id, '实录保持', readback.walk()['arrivals'])
            for element in records:
                print('  已批准纸单：站序', element['data-stations'])
            assert len(_approved(readback)) == 3

            # 另开同一发行的一次走览，交换两张短单批准次序。
            guide_page = browser.get(f'/guides/{guide_id}')
            second_id = _complete_walk(browser, guide_page)
            second_loop = _preview(browser, second_id, fixture, 'loop')
            second_prefix = _preview(browser, second_id, fixture, 'prefix')
            second_suffix = _preview(browser, second_id, fixture, 'suffix')
            browser.post(
                f'/walks/{second_id}/supplements/approve',
                _approve_forms(second_loop, second_id)[0],
            )
            browser.post(
                f'/walks/{second_id}/supplements/approve',
                second_prefix.form(f'/walks/{second_id}/supplements/approve'),
            )
            conflict = browser.post(
                f'/walks/{second_id}/supplements/approve',
                second_suffix.form(f'/walks/{second_id}/supplements/approve'),
            )
            assert conflict.status == 409
            assert conflict.by_id['paper-review']['data-result'] == 'none'
            print('[交换] 走览', second_id, '先 prefix 后 suffix，后交 suffix 返回 409 无解')

            # 另存新设施图并发行新的直达导览。
            new_guide = _issue_guide(browser, fixture['new_map'])
            assert new_guide.itinerary()['stations'] == ['S', 'T']
            print('[改图] 新发行', new_guide.id_for('guide'), '站序',
                  new_guide.itinerary()['stations'])

        # 重开服务后按原号查原实录与已批准纸单。
        with running_gallery(database) as reopened:
            page = reopened.get(f'/walks/{walk_id}')
            assert page.status == 200
            assert page.walk()['arrivals'] == ['S', 'J', 'K', 'T']
            assert len(_approved(page)) == 3
            review = reopened.post(
                f'/walks/{walk_id}/supplements/preview', _paper(fixture, 'loop')
            )
            assert review.by_id['paper-review']['data-result'] == 'unique'
            instance = _instances(review)[0]
            assert json.loads(instance['data-stations'])[3] == 'A'
            print('[重开] 原走览号', walk_id, '仍按旧图复核，当前结论 =',
                  review.by_id['paper-review']['data-result'])
            print('[重开] 原实录', page.walk()['arrivals'], '已批准纸单 3 份，冲突纸单未入账')

    print('DEMO OK')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(run())
    except AssertionError as error:
        print(f'DEMO FAILED: {error}', file=sys.stderr)
        raise SystemExit(1)
