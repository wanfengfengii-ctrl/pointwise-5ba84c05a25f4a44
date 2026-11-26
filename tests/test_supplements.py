import json
from pathlib import Path

from tests.support import GalleryTestCase


FIXTURE_PATH = Path(__file__).resolve().parents[1] / 'samples' / 'paper-walk.json'


def load_fixture() -> dict:
    return json.loads(FIXTURE_PATH.read_text(encoding='utf-8'))


class PaperSupplementTests(GalleryTestCase):
    def setUp(self):
        super().setUp()
        self.fixture = load_fixture()
        self.walk_id = self._open_completed_walk(self.fixture['map'], allowed='')

    def _save(self, document: dict):
        fields = {key: json.dumps(rows, ensure_ascii=False) for key, rows in document.items()}
        page = self.browser.post('/maps', fields)
        self.assertEqual(page.status, 201, page.body)
        return page

    def _open_completed_walk(self, map_document: dict, *, allowed: str = '') -> int:
        saved = self._save(map_document)
        proof_fields = saved.form('/proofs')
        proof_fields.update(start='S', end='T', allowed=allowed)
        proof = self.browser.post('/proofs', proof_fields)
        self.assertEqual(proof.status, 201, proof.body)
        guide = self.browser.post('/guides', proof.form('/guides'))
        self.assertEqual(guide.status, 201, guide.body)
        walk = self.browser.post('/walks', guide.form('/walks'))
        walk_id = walk.id_for('walk')
        for ordinal, station in enumerate(('J', 'K', 'T'), start=1):
            walk = self.browser.post(
                f'/walks/{walk_id}/arrivals',
                {'station': station, 'ordinal': str(ordinal)},
            )
            self.assertEqual(walk.status, 200, walk.body)
        self.assertEqual(walk.walk()['status'], 'complete')
        return walk_id

    def _paper_fields(self, name: str) -> dict:
        paper = self.fixture['papers'][name]
        return {
            'from_ordinal': str(paper['from_ordinal']),
            'to_ordinal': str(paper['to_ordinal']),
            'hops': str(paper['hops']),
            'marks': json.dumps(paper['marks']),
            'source': paper['source'],
        }

    def _preview(self, name: str):
        return self.browser.post(
            f'/walks/{self.walk_id}/supplements/preview', self._paper_fields(name)
        )

    def _approve_forms(self, page, walk_id: int | None = None) -> list[dict]:
        target = self.walk_id if walk_id is None else walk_id
        action = f'/walks/{target}/supplements/approve'
        return [fields for form_action, fields in page.forms if form_action == action]

    def _approved_items(self, page) -> list[dict]:
        return [element for element in page.elements if element.get('data-kind') == 'supplement']

    def test_completed_page_offers_supplement_entry(self):
        page = self.browser.get(f'/walks/{self.walk_id}')
        self.assertEqual(page.status, 200)
        self.assertIn('supplements', page.by_id)
        preview_form = page.form(f'/walks/{self.walk_id}/supplements/preview')
        self.assertEqual(set(preview_form), {'from_ordinal', 'to_ordinal', 'hops', 'marks', 'source'})
        self.assertEqual(page.by_id['supplement-list']['data-empty'], 'true')

    def test_preview_conclusions(self):
        loop = self._preview('loop')
        self.assertEqual(loop.by_id['paper-review']['data-result'], 'multiple')
        instances = [node for node in loop.elements if node.get('data-kind') == 'instance']
        self.assertEqual(
            [json.loads(node['data-stations']) for node in instances],
            [
                ['S', 'J', 'K', 'A', 'J', 'K', 'T'],
                ['S', 'J', 'K', 'B', 'J', 'K', 'T'],
            ],
        )
        for node in instances:
            self.assertEqual(json.loads(node['data-positions']), [])

        suffix = self._preview('suffix')
        self.assertEqual(suffix.by_id['paper-review']['data-result'], 'unique')
        form = suffix.form(f'/walks/{self.walk_id}/supplements/approve')
        self.assertEqual(json.loads(form['stations']), ['J', 'K', 'T'])
        self.assertEqual(json.loads(form['positions']), [1])

        prefix = self._preview('prefix')
        self.assertEqual(prefix.by_id['paper-review']['data-result'], 'unique')
        form = prefix.form(f'/walks/{self.walk_id}/supplements/approve')
        self.assertEqual(json.loads(form['stations']), ['S', 'J', 'K'])
        self.assertEqual(json.loads(form['positions']), [1])

        marked = self._preview('marked')
        self.assertEqual(marked.by_id['paper-review']['data-result'], 'multiple')
        instances = [node for node in marked.elements if node.get('data-kind') == 'instance']
        self.assertEqual(len(instances), 4)
        self.assertEqual({json.loads(node['data-positions'])[0] for node in instances}, {2, 5})

        for name in ('restricted', 'closed'):
            page = self._preview(name)
            self.assertEqual(page.by_id['paper-review']['data-result'], 'none')
            self.assertEqual(self._approve_forms(page), [])

        # 预览不落账。
        self.assertEqual(self.rows('SELECT id FROM walk_supplements'), [])

    def test_interleaved_approval_and_stale_forms(self):
        loop = self._preview('loop')
        suffix = self._preview('suffix')
        prefix = self._preview('prefix')
        loop_forms = self._approve_forms(loop)
        via_a, via_b = loop_forms
        self.assertEqual(json.loads(via_a['stations'])[3], 'A')
        self.assertEqual(json.loads(via_b['stations'])[3], 'B')

        approved = self.browser.post(
            f'/walks/{self.walk_id}/supplements/approve', via_a
        )
        self.assertEqual(approved.status, 200, approved.body)
        self.assertEqual(len(self._approved_items(approved)), 1)

        # 旧页上的 suffix 表单仍代表当时那张纸单，且与经 A 走法相容。
        approved = self.browser.post(
            f'/walks/{self.walk_id}/supplements/approve',
            suffix.form(f'/walks/{self.walk_id}/supplements/approve'),
        )
        self.assertEqual(approved.status, 200)
        self.assertEqual(len(self._approved_items(approved)), 2)

        # 此后旧 prefix 表单失效：当前结论无解，原实录和已批准补录不变。
        rejected = self.browser.post(
            f'/walks/{self.walk_id}/supplements/approve',
            prefix.form(f'/walks/{self.walk_id}/supplements/approve'),
        )
        self.assertEqual(rejected.status, 409)
        self.assertEqual(rejected.by_id['paper-review']['data-result'], 'none')
        self.assertEqual(len(self._approved_items(self.browser.get(f'/walks/{self.walk_id}'))), 2)

        # 经 B 的旧表单同样被拒，该纸单当前结论为唯一（只剩经 A）。
        rejected_b = self.browser.post(
            f'/walks/{self.walk_id}/supplements/approve', via_b
        )
        self.assertEqual(rejected_b.status, 409)
        self.assertEqual(rejected_b.by_id['paper-review']['data-result'], 'unique')
        instances = [node for node in rejected_b.elements if node.get('data-kind') == 'instance']
        self.assertEqual(len(instances), 1)
        self.assertEqual(json.loads(instances[0]['data-stations'])[3], 'A')

    def test_reversed_short_slip_order(self):
        # 另开同一发行的一次走览，交换两张短单批准次序，后交矛盾单退回。
        guide_id = int(
            self.browser.get(f'/walks/{self.walk_id}').by_id['walk']['data-guide']
        )
        second = self.browser.post('/walks', {'guide_id': str(guide_id)})
        walk_id = second.id_for('walk')
        for ordinal, station in enumerate(('J', 'K', 'T'), start=1):
            self.assertEqual(
                self.browser.post(
                    f'/walks/{walk_id}/arrivals',
                    {'station': station, 'ordinal': str(ordinal)},
                ).status,
                200,
            )

        def preview(name):
            paper = self.fixture['papers'][name]
            return self.browser.post(
                f'/walks/{walk_id}/supplements/preview',
                {
                    'from_ordinal': str(paper['from_ordinal']),
                    'to_ordinal': str(paper['to_ordinal']),
                    'hops': str(paper['hops']),
                    'marks': json.dumps(paper['marks']),
                    'source': paper['source'],
                },
            )

        loop = preview('loop')
        prefix = preview('prefix')
        suffix = preview('suffix')
        via_a = self._approve_forms(loop, walk_id)[0]
        self.assertEqual(
            self.browser.post(
                f'/walks/{walk_id}/supplements/approve', via_a
            ).status,
            200,
        )
        self.assertEqual(
            self.browser.post(
                f'/walks/{walk_id}/supplements/approve',
                prefix.form(f'/walks/{walk_id}/supplements/approve'),
            ).status,
            200,
        )
        conflict = self.browser.post(
            f'/walks/{walk_id}/supplements/approve',
            suffix.form(f'/walks/{walk_id}/supplements/approve'),
        )
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.by_id['paper-review']['data-result'], 'none')
        self.assertEqual(
            len(self.rows(
                'SELECT id FROM walk_supplements WHERE walk_id = ?', (walk_id,)
            )),
            2,
        )

    def test_marked_positions_and_readback(self):
        loop = self._preview('loop')
        via_a = self._approve_forms(loop)[0]
        self.assertEqual(
            self.browser.post(
                f'/walks/{self.walk_id}/supplements/approve', via_a
            ).status,
            200,
        )
        suffix = self._preview('suffix')
        self.assertEqual(
            self.browser.post(
                f'/walks/{self.walk_id}/supplements/approve',
                suffix.form(f'/walks/{self.walk_id}/supplements/approve'),
            ).status,
            200,
        )
        marked = self._preview('marked')
        instances = [node for node in marked.elements if node.get('data-kind') == 'instance']
        self.assertEqual(len(instances), 2)
        for node in instances:
            self.assertEqual(
                json.loads(node['data-stations']),
                ['S', 'J', 'K', 'A', 'J', 'K', 'T'],
            )
        self.assertEqual({json.loads(node['data-positions'])[0] for node in instances}, {2, 5})

        chosen = next(
            fields for fields in self._approve_forms(marked)
            if json.loads(fields['positions']) == [5]
        )
        approved = self.browser.post(
            f'/walks/{self.walk_id}/supplements/approve', chosen
        )
        self.assertEqual(approved.status, 200)

        readback = self.browser.get(f'/walks/{self.walk_id}')
        items = self._approved_items(readback)
        loop_item = next(
            node for node in items
            if node['data-from'] == '0' and node['data-hops'] == '6'
            and node['data-to'] == '3'
        )
        # 同一 <li> 内的落点段落携带抄录与位置。
        marked_node = next(
            node for node in readback.elements
            if 'data-marks' in node and node['data-marks'] == '["K"]'
            and node['data-positions'] == '[5]'
        )
        self.assertEqual(json.loads(marked_node['data-positions']), [5])
        self.assertEqual(json.loads(marked_node['data-marks']), ['K'])
        # 原确认 K 因 suffix 落在下标 5，纸单抄录仍可按所选位置查回。
        self.assertEqual(
            self.browser.get(f'/walks/{self.walk_id}').walk()['arrivals'],
            ['S', 'J', 'K', 'T'],
        )

    def test_staff_and_closed_marks_unsolvable(self):
        for name in ('restricted', 'closed'):
            page = self._preview(name)
            self.assertEqual(page.by_id['paper-review']['data-result'], 'none')
        self.assertEqual(self.rows('SELECT id FROM walk_supplements'), [])

    def test_validation_and_status_codes(self):
        action = f'/walks/{self.walk_id}/supplements/preview'
        base = self._paper_fields('prefix')
        bad_cases = [
            {'from_ordinal': '2', 'to_ordinal': '1'},
            {'hops': '0'},
            {'hops': '-1'},
            {'source': '   '},
            {'marks': 'K'},
            {'from_ordinal': '9'},
            {'from_ordinal': 'x'},
            {'marks': '["K", 5]'},
        ]
        for change in bad_cases:
            with self.subTest(change=change):
                fields = dict(base)
                fields.update(change)
                self.assertEqual(self.browser.post(action, fields).status, 400)
        self.assertEqual(self.rows('SELECT id FROM walk_supplements'), [])

        # 站号语法有效但无合格走法，作为无解结论而非 400。
        page = self._preview('closed')
        self.assertEqual(page.status, 200)
        self.assertEqual(page.by_id['paper-review']['data-result'], 'none')

        # 正在走览的记录返回 409。
        guide_id = int(self.browser.get(f'/walks/{self.walk_id}').by_id['walk']['data-guide'])
        walking = self.browser.post('/walks', {'guide_id': str(guide_id)})
        walking_id = walking.id_for('walk')
        response = self.browser.post(
            f'/walks/{walking_id}/supplements/preview', self._paper_fields('prefix')
        )
        self.assertEqual(response.status, 409)
        response = self.browser.post(
            f'/walks/{walking_id}/supplements/approve',
            {**self._paper_fields('prefix'), 'stations': '["S","J","K"]', 'positions': '[1]'},
        )
        self.assertEqual(response.status, 409)

        # 未知走览 404。
        self.assertEqual(
            self.browser.post(
                '/walks/999999/supplements/preview', self._paper_fields('prefix')
            ).status,
            404,
        )

    def test_tampered_approval_is_conflict(self):
        loop = self._preview('loop')
        forms = self._approve_forms(loop)
        via_a, via_b = forms
        # 先批准经 A 的实例，再用旧表单把站序篡改为经 B：与已批准走法冲突。
        self.assertEqual(
            self.browser.post(
                f'/walks/{self.walk_id}/supplements/approve', via_a
            ).status,
            200,
        )
        tampered = dict(via_a)
        tampered['stations'] = json.dumps(
            ['S', 'J', 'K', 'B', 'J', 'K', 'T']
        )
        response = self.browser.post(
            f'/walks/{self.walk_id}/supplements/approve', tampered
        )
        self.assertEqual(response.status, 409)
        self.assertEqual(response.by_id['paper-review']['data-result'], 'unique')
        self.assertEqual(
            len(self.rows('SELECT id FROM walk_supplements')), 1
        )

        # 语法损坏的实例按 400 拒收，且不落账。
        broken = dict(via_b)
        broken['positions'] = 'not-json'
        self.assertEqual(
            self.browser.post(
                f'/walks/{self.walk_id}/supplements/approve', broken
            ).status,
            400,
        )
        self.assertEqual(
            len(self.rows('SELECT id FROM walk_supplements')), 1
        )

    def test_approval_forms_carry_full_revalidation_fields(self):
        marked = self._preview('marked')
        forms = self._approve_forms(marked)
        self.assertTrue(forms)
        required = {
            'from_ordinal', 'to_ordinal', 'hops', 'marks', 'source', 'stations', 'positions',
        }
        paper = self.fixture['papers']['marked']
        for form in forms:
            self.assertEqual(set(form), required)
            self.assertEqual(form['from_ordinal'], str(paper['from_ordinal']))
            self.assertEqual(form['to_ordinal'], str(paper['to_ordinal']))
            self.assertEqual(form['hops'], str(paper['hops']))
            self.assertEqual(json.loads(form['marks']), paper['marks'])
            self.assertEqual(form['source'], paper['source'])
            instance = next(
                node for node in marked.elements
                if node.get('data-kind') == 'instance'
                and node['data-positions'] == form['positions']
                and node['data-stations'] == form['stations']
            )
            self.assertEqual(form['stations'], instance['data-stations'])
            self.assertEqual(form['positions'], instance['data-positions'])

    def test_original_record_remains_authoritative(self):
        loop = self._preview('loop')
        via_a = self._approve_forms(loop)[0]
        self.assertEqual(
            self.browser.post(
                f'/walks/{self.walk_id}/supplements/approve', via_a
            ).status,
            200,
        )
        page = self.browser.get(f'/walks/{self.walk_id}')
        walk = page.walk()
        self.assertEqual(walk['arrivals'], ['S', 'J', 'K', 'T'])
        self.assertEqual(walk['ordinals'], [0, 1, 2, 3])
        self.assertEqual(walk['status'], 'complete')
        # 未被补录覆盖的相邻确认仍按原段展示，补录清单另列锚点与出处。
        items = self._approved_items(page)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['data-from'], '0')
        self.assertEqual(items[0]['data-to'], '3')
        self.assertEqual(items[0]['data-hops'], '6')

    def test_review_uses_original_issue_after_remap_and_restart(self):
        # 先在旧图上批准经 A 的 loop 与 suffix。
        loop = self._preview('loop')
        prefix_early = self._preview('prefix')
        self.assertEqual(
            self.browser.post(
                f'/walks/{self.walk_id}/supplements/approve',
                self._approve_forms(loop)[0],
            ).status,
            200,
        )
        suffix = self._preview('suffix')
        self.assertEqual(
            self.browser.post(
                f'/walks/{self.walk_id}/supplements/approve',
                suffix.form(f'/walks/{self.walk_id}/supplements/approve'),
            ).status,
            200,
        )
        # 让一张冲突纸单的旧表单留在“未入账”状态：当前复核已无解。
        current_prefix = self._preview('prefix')
        self.assertEqual(current_prefix.by_id['paper-review']['data-result'], 'none')
        conflict = self.browser.post(
            f'/walks/{self.walk_id}/supplements/approve',
            prefix_early.form(f'/walks/{self.walk_id}/supplements/approve'),
        )
        self.assertEqual(conflict.status, 409)
        self.assertEqual(conflict.by_id['paper-review']['data-result'], 'none')

        # 另存新设施图并发行新的直达导览。
        new_saved = self._save(self.fixture['new_map'])
        proof_fields = new_saved.form('/proofs')
        proof_fields.update(start='S', end='T', allowed='')
        new_proof = self.browser.post('/proofs', proof_fields)
        self.assertEqual(new_proof.status, 201)
        new_guide = self.browser.post('/guides', new_proof.form('/guides'))
        self.assertEqual(new_guide.status, 201)
        self.assertEqual(new_guide.itinerary()['stations'], ['S', 'T'])

        # 重开服务后按原号查原实录与已批准纸单，冲突纸单未入账。
        from tests.support import running_gallery

        with running_gallery(self.database) as reopened:
            page = reopened.get(f'/walks/{self.walk_id}')
            self.assertEqual(page.status, 200)
            self.assertEqual(page.walk()['arrivals'], ['S', 'J', 'K', 'T'])
            items = [node for node in page.elements if node.get('data-kind') == 'supplement']
            self.assertEqual(len(items), 2)
            # 原走览仍按旧图复核：已批准的经 A 走法把当前结论收窄为唯一实例。
            review = reopened.post(
                f'/walks/{self.walk_id}/supplements/preview', self._paper_fields('loop')
            )
            self.assertEqual(review.by_id['paper-review']['data-result'], 'unique')
            routes = {
                tuple(json.loads(node['data-stations']))
                for node in review.elements
                if node.get('data-kind') == 'instance'
            }
            self.assertEqual(routes, {('S', 'J', 'K', 'A', 'J', 'K', 'T')})
            # 改图后旧图里才有的环廊绕行仍可复核，且受限/停用站仍无解。
            self.assertEqual(
                reopened.post(
                    f'/walks/{self.walk_id}/supplements/preview',
                    self._paper_fields('restricted'),
                ).by_id['paper-review']['data-result'],
                'none',
            )
            # 新图上的新走览不携带旧补录。
            fresh = reopened.post('/walks', new_guide.form('/walks'))
            fresh_id = fresh.id_for('walk')
            fresh_page = reopened.get(f'/walks/{fresh_id}')
            self.assertNotIn('supplements', fresh_page.by_id)
