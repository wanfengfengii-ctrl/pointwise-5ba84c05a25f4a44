import json

from gallery.maps.revisions import get_revision
from gallery.supplements.records import ApprovedSupplement, add_supplement, list_supplements
from gallery.supplements.review import (
    Instance,
    Slip,
    SupplementInputError,
    approved_segments,
    check_approval,
    eligible_outgoing,
    parse_slip_fields,
    review_slip,
    validate_anchors,
)
from gallery.walks.completion import WalkStatus
from gallery.web.html import (
    render_form,
    render_hidden_field,
    render_input,
    text,
)


class SupplementClosed(ValueError):
    """走览仍在进行，暂不受理纸本补录。"""


def _review_context(connection, walk_id: int):
    from gallery.walks.history import get_walk_record

    record = get_walk_record(connection, walk_id)
    if record.status != WalkStatus.COMPLETE:
        raise SupplementClosed('本次走览尚未结案，不能办理纸本补录。')
    guide = _load_guide(connection, record.guide_id)
    revision = get_revision(connection, guide.revision_id)
    outgoing = eligible_outgoing(revision, guide.allowed)
    approved = list_supplements(connection, walk_id)
    return record, guide, outgoing, approved


def _load_guide(connection, guide_id: int):
    from gallery.issues.receipts import get_guide_receipt

    return get_guide_receipt(connection, guide_id)


def render_supplement_panel(connection, walk_id: int) -> str:
    """结案走览页上的补录入口与已批准纸单清单。"""
    from gallery.walks.history import get_walk_record

    record = get_walk_record(connection, walk_id)
    if record.status != WalkStatus.COMPLETE:
        return ''
    approved = list_supplements(connection, walk_id)
    body = (
        '<section id="supplements" aria-label="纸本补录">'
        '<h2>纸本走览补录</h2>'
        f'{render_preview_form(walk_id)}'
        f'{render_approved_list(walk_id, approved)}'
        '</section>'
    )
    return body


def render_preview_form(walk_id: int) -> str:
    fields = ''.join((
        render_input('from_ordinal', '起锚原序次'),
        render_input('to_ordinal', '止锚原序次'),
        render_input('hops', '两锚间通道总数'),
        '<label>纸面抄录站号 JSON<textarea name="marks" rows="3" spellcheck="false">[]</textarea></label>',
        render_input('source', '纸单出处'),
    ))
    return render_form(f'/walks/{walk_id}/supplements/preview', fields, '预览补录')


def render_approved_list(walk_id: int, approved) -> str:
    if not approved:
        return '<p id="supplement-list" data-empty="true">尚无已批准纸单。</p>'
    items = ''.join(_render_approved(walk_id, item) for item in approved)
    return f'<ol id="supplement-list" data-empty="false">{items}</ol>'


def _render_approved(walk_id: int, item: ApprovedSupplement) -> str:
    marks = json.dumps(item.marks, ensure_ascii=False)
    positions = json.dumps(item.positions)
    stations = json.dumps(item.stations, ensure_ascii=False)
    marks_detail = _render_mark_detail(item)
    return (
        f'<li data-kind="supplement" data-id="{item.id}" data-walk="{walk_id}"'
        f' data-from="{item.from_ordinal}" data-to="{item.to_ordinal}" data-hops="{item.hops}">'
        f'<p>纸单 {item.id}：原序次 {item.from_ordinal} → {item.to_ordinal}，'
        f'通道 {item.hops} 条，出处 <cite>{text(item.source)}</cite></p>'
        f'<p data-stations=\'{text(stations)}\'>完整站序：{_station_chain(item.stations)}</p>'
        f'<p data-marks=\'{text(marks)}\' data-positions=\'{text(positions)}\'>'
        f'抄录落点：{marks_detail}</p></li>'
    )


def _render_mark_detail(item: ApprovedSupplement) -> str:
    if not item.marks:
        return '只记总数，无抄录站号。'
    parts = [
        f'{text(mark)} 出现于下标 {position}（站号 {text(item.stations[position])}）'
        for mark, position in zip(item.marks, item.positions)
    ]
    return '；'.join(parts)


def _station_chain(stations: tuple[str, ...]) -> str:
    return ' → '.join(text(station) for station in stations)


def submit_preview(connection, walk_id: int, fields: dict[str, str]) -> str:
    record, _guide, outgoing, approved = _review_context(connection, walk_id)
    slip = parse_slip_fields(fields)
    validate_anchors(slip, record.arrivals)
    review = review_slip(slip, record.arrivals, outgoing, approved_segments(approved))
    return render_review_page(walk_id, review)


def submit_approval(connection, walk_id: int, fields: dict[str, str]) -> tuple[bool, str]:
    """返回 (是否受理, 页面)。拒收时页面为该纸单的当前复核结论。"""
    record, _guide, outgoing, approved = _review_context(connection, walk_id)
    slip = parse_slip_fields(fields)
    validate_anchors(slip, record.arrivals)
    instance = _parse_instance(fields)
    valid, current = check_approval(
        slip, instance, record.arrivals, outgoing, approved_segments(approved)
    )
    if not valid:
        return False, render_review_page(walk_id, current)
    add_supplement(connection, walk_id, slip, instance.stations, instance.positions)
    return True, render_approved_walk(connection, walk_id)


def _parse_instance(fields: dict[str, str]) -> Instance:
    try:
        stations = tuple(json.loads(fields.get('stations', '[]')))
        positions = tuple(json.loads(fields.get('positions', '[]')))
    except (ValueError, TypeError) as error:
        raise SupplementInputError('实例站序或位置须为 JSON 数组。') from error
    if not stations or not all(isinstance(station, str) for station in stations):
        raise SupplementInputError('实例站序须为非空站号字符串数组。')
    if not all(isinstance(position, int) and not isinstance(position, bool) for position in positions):
        raise SupplementInputError('抄录位置须为整数数组。')
    return Instance(stations, positions)


def render_review_page(walk_id: int, review) -> str:
    slip = review.slip
    slip_summary = (
        f'<p>原序次 {slip.from_ordinal} → {slip.to_ordinal} · 通道 {slip.hops} 条'
        f' · 出处 <cite>{text(slip.source)}</cite></p>'
        f'<p>抄录站号：{text(json.dumps(slip.marks, ensure_ascii=False))}</p>'
    )
    instances = ''.join(
        _render_instance(walk_id, slip, index, instance)
        for index, instance in enumerate(review.instances)
    ) or '<p>没有满足共同走法的实例。</p>'
    notice = '<p class="hint">预览不落账；批准后才固定所选实例。</p>'
    return (
        f'<section id="paper-review" data-result="{review.result}"'
        f' data-walk="{walk_id}">'
        f'<h1>纸单复核（走览 {walk_id}）</h1>'
        f'{slip_summary}'
        f'<h2>当前结论：{_result_label(review.result)}</h2>'
        f'{notice}{instances}'
        f'<p><a href="/walks/{walk_id}">返回走览页</a></p>'
        '</section>'
    )


def _result_label(result: str) -> str:
    return {'none': '无解', 'unique': '唯一', 'multiple': '多解'}[result]


def _render_instance(walk_id: int, slip: Slip, index: int, instance: Instance) -> str:
    stations_json = json.dumps(instance.stations, ensure_ascii=False)
    positions_json = json.dumps(instance.positions)
    marks_detail = _instance_marks(slip, instance)
    fields = ''.join((
        render_hidden_field('from_ordinal', slip.from_ordinal),
        render_hidden_field('to_ordinal', slip.to_ordinal),
        render_hidden_field('hops', slip.hops),
        render_hidden_field('marks', json.dumps(slip.marks, ensure_ascii=False)),
        render_hidden_field('source', slip.source),
        render_hidden_field('stations', stations_json),
        render_hidden_field('positions', positions_json),
    ))
    form = render_form(f'/walks/{walk_id}/supplements/approve', fields, '批准该实例')
    return (
        f'<div class="paper-instance" data-kind="instance" data-index="{index}"'
        f' data-stations=\'{text(stations_json)}\' data-positions=\'{text(positions_json)}\'>'
        f'<h3>实例 {index + 1}：{_station_chain(instance.stations)}</h3>'
        f'<p>{marks_detail}</p>{form}</div>'
    )


def _instance_marks(slip: Slip, instance: Instance) -> str:
    if not slip.marks:
        return '本纸单只记通道总数。'
    parts = [
        f'抄录 {text(mark)} → 下标 {position}（第 {position + 1} 个经过，'
        f'站号 {text(instance.stations[position])}）'
        for mark, position in zip(slip.marks, instance.positions)
    ]
    return '；'.join(parts)


def render_approved_walk(connection, walk_id: int) -> str:
    from gallery.web.walk_pages import render_walk_page

    return render_walk_page(connection, walk_id)
