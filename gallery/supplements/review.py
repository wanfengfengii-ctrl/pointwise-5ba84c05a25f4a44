"""纸本走览补录的共同走法核对引擎。

只用原发行封存时的设施修订、启用状态与访客通行标签构图；改图或重新发行
不影响已经封存走览的复核。预览不落账，结论按加入正在查看的实例后的批准
集合计算。

共同走法模型
------------
一条共同走法是有向通道拼成的站序。每个原确认序数 o 落在走法中的某个全局
位置 p(o)，要求：

* p 按序数严格递增，p(0) = 0（走法从初始原确认起站开始）；
* 对每段批准补录 [a, b]，存在非负段起点 s，使段内站序 stations 嵌在
  全局位置 s..s+len(stations)-1，且每个覆盖序数 o 满足
  p(o) = s + l，其中 l 是 stations 中与 arrivals[o] 同名的落点；
* 两段重叠时，共享序数必须指向同一次经过（同一全局位置），重叠站序一致；
* 相邻原确认未被任何一段一并覆盖时，p(o+1) = p(o) + 1，即沿用原发行那一段。

枚举规模很小（走览只有数个确认、每段数个落点），直接回溯段起点与落点。
"""

import json
from dataclasses import dataclass

from gallery.maps.revisions import MapRevision
from gallery.routes.eligibility import build_eligible_graph


# 环廊绕行可能产生大量走法；超过上限时只保留前若干个稳定实例，结论仍为多解。
INSTANCE_CAP = 500
HOPS_CAP = 10_000
RESULT_NONE = 'none'
RESULT_UNIQUE = 'unique'
RESULT_MULTIPLE = 'multiple'


class SupplementInputError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Slip:
    from_ordinal: int
    to_ordinal: int
    hops: int
    marks: tuple[str, ...]
    source: str


@dataclass(frozen=True, slots=True)
class Instance:
    stations: tuple[str, ...]
    positions: tuple[int, ...]

    @property
    def hops(self) -> int:
        return len(self.stations) - 1


@dataclass(frozen=True, slots=True)
class Segment:
    """一段已固定的共同走法区间，站序含两端锚点。"""

    from_ordinal: int
    to_ordinal: int
    stations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Review:
    slip: Slip
    result: str
    instances: tuple[Instance, ...]
    truncated: bool


def eligible_outgoing(revision: MapRevision, allowed: tuple[str, ...]) -> dict[str, dict[str, int]]:
    """按原发行的设施修订、启用状态和通行标签过滤有向通道。"""
    return build_eligible_graph(revision, allowed).outgoing


def parse_slip_fields(fields: dict[str, str]) -> Slip:
    from_ordinal = _parse_index(fields.get('from_ordinal', ''), '起序次')
    to_ordinal = _parse_index(fields.get('to_ordinal', ''), '止序次')
    if not from_ordinal < to_ordinal:
        raise SupplementInputError('起序次须小于止序次。')
    hops = _parse_index(fields.get('hops', ''), '通道数')
    if hops < 1:
        raise SupplementInputError('通道数须为正整数。')
    if hops > HOPS_CAP:
        raise SupplementInputError(f'通道数超出可核对上限 {HOPS_CAP}。')
    source = fields.get('source', '').strip()
    if not source:
        raise SupplementInputError('纸单出处不能为空。')
    try:
        marks_document = json.loads(fields.get('marks', '[]'))
    except ValueError as error:
        raise SupplementInputError('抄录站号须为 JSON 数组。') from error
    if not isinstance(marks_document, list) or not all(isinstance(mark, str) for mark in marks_document):
        raise SupplementInputError('抄录站号须为站号字符串组成的 JSON 数组。')
    return Slip(from_ordinal, to_ordinal, hops, tuple(marks_document), source)


def _parse_index(value: str, label: str) -> int:
    if not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise SupplementInputError(f'{label}须为十进制非负整数。')
    number = int(value)
    if number > 2**63 - 1:
        raise SupplementInputError(f'{label}超出整数范围。')
    return number


def validate_anchors(slip: Slip, arrivals: tuple[str, ...]) -> None:
    last_ordinal = len(arrivals) - 1
    if not 0 <= slip.from_ordinal < slip.to_ordinal <= last_ordinal:
        raise SupplementInputError('两锚序次须是本走览已存在的原确认序次。')


def enumerate_walks(outgoing: dict[str, dict[str, int]], start: str, end: str, hops: int):
    """枚举恰走 hops 条有向通道、从 start 到 end 的去重站序（字典序）。"""
    if start not in outgoing or end not in outgoing:
        return
    prefix = [start]

    def extend(remaining: int):
        if remaining == 0:
            if prefix[-1] == end:
                yield tuple(prefix)
            return
        current = prefix[-1]
        for target in sorted(outgoing.get(current, ())):
            prefix.append(target)
            yield from extend(remaining - 1)
            prefix.pop()

    yield from extend(hops)


def mark_positions(stations: tuple[str, ...], marks: tuple[str, ...]) -> list[tuple[int, ...]]:
    """为每份抄录选取严格递增且落在两锚之间的出现位置；返回全部组合。"""
    choices: list[list[int]] = []
    for mark in marks:
        options = [index for index in range(1, len(stations) - 1) if stations[index] == mark]
        if not options:
            return []
        choices.append(options)
    positions: list[tuple[int, ...]] = []

    def combine(index: int, lower: int, chosen: list[int]) -> None:
        if index == len(choices):
            positions.append(tuple(chosen))
            return
        for position in choices[index]:
            if position > lower:
                chosen.append(position)
                combine(index + 1, position, chosen)
                chosen.pop()

    combine(0, 0, [])
    return positions


def build_instances(
    outgoing: dict[str, dict[str, int]],
    slip: Slip,
    arrivals: tuple[str, ...],
) -> tuple[tuple[Instance, ...], bool]:
    start = arrivals[slip.from_ordinal]
    end = arrivals[slip.to_ordinal]
    instances: list[Instance] = []
    seen: set[tuple[tuple[str, ...], tuple[int, ...]]] = set()
    for stations in enumerate_walks(outgoing, start, end, slip.hops):
        position_sets = mark_positions(stations, slip.marks) if slip.marks else [()]
        for positions in position_sets:
            key = (stations, positions)
            if key in seen:
                continue
            seen.add(key)
            instances.append(Instance(stations, positions))
            if len(instances) >= INSTANCE_CAP:
                return tuple(instances), True
    return tuple(instances), False


def segment_landing_options(
    segment: Segment, arrivals: tuple[str, ...]
) -> dict[int, tuple[int, ...]] | None:
    """段内每个原确认序数的可行段内落点。

    首尾锚点固定在段端；内部原确认取段内严格递增的同名经过。落点尚未被
    其他纸单固定时保留全部候选，由共同走法回溯和后交纸单逐步收窄。
    """
    options: dict[int, tuple[int, ...]] = {}
    lower = 0
    last = len(segment.stations) - 1
    for ordinal in range(segment.from_ordinal, segment.to_ordinal + 1):
        station = arrivals[ordinal]
        if ordinal == segment.from_ordinal:
            candidates = (0,) if segment.stations[0] == station else ()
        elif ordinal == segment.to_ordinal:
            candidates = (last,) if segment.stations[last] == station and last > lower else ()
        else:
            candidates = tuple(
                index for index in range(lower + 1, last) if segment.stations[index] == station
            )
        if not candidates:
            return None
        options[ordinal] = candidates
        lower = candidates[0]
    return options


def jointly_feasible(
    arrivals: tuple[str, ...],
    segments: tuple[Segment, ...],
) -> bool:
    """各批准段能否拼成同一条共同走法。

    逐段决定它在共同走法中的起点 s 和段内每个覆盖序数的落点；序数的全局
    位置即 s + 落点，必须与其他段对同一序数的赋值一致。两段在全局位置上
    重叠时，重叠位置的实际站序必须逐站一致。另需满足序数间严格递增，以及
    未覆盖相邻确认沿用原发行一段（位置差 1）。段数与落点都是有限小集合，
    直接回溯。
    """
    landing_by_segment: list[dict[int, tuple[int, ...]]] = []
    for segment in segments:
        landings = segment_landing_options(segment, arrivals)
        if landings is None:
            return False
        landing_by_segment.append(landings)

    # 共同走法的位置总量不超过“各段长度之和 + 未覆盖相邻确认的单段数”，
    # 段起点在该容量内取值即可无遗漏。
    capacity = sum(len(segment.stations) for segment in segments) + len(arrivals)
    # positions[o] 是原确认序数 o 在共同走法中的全局位置；
    # global_stations[p] 是已经落位的段在全局位置 p 上的站号。
    positions: dict[int, int] = {0: 0}
    global_stations: dict[int, str] = {}

    def place(index: int) -> bool:
        if index == len(segments):
            return _finish_uncovered(segments, dict(positions), len(arrivals))
        segment = segments[index]
        landings = landing_by_segment[index]
        starts = _segment_starts(segment, landings, positions, capacity)
        for start in starts:
            for assignment in _fit_segment(segment, landings, start, positions):
                occupied = _segment_slots(segment, start, global_stations)
                if occupied is None:
                    continue
                previous_positions = {ordinal: positions.get(ordinal) for ordinal in assignment}
                previous_slots = {slot: global_stations.get(slot) for slot in occupied}
                positions.update(assignment)
                global_stations.update(occupied)
                if place(index + 1):
                    return True
                for ordinal, old_value in previous_positions.items():
                    if old_value is None:
                        del positions[ordinal]
                    else:
                        positions[ordinal] = old_value
                for slot, old_value in previous_slots.items():
                    if old_value is None:
                        del global_stations[slot]
                    else:
                        global_stations[slot] = old_value
        return False

    if not segments:
        return _finish_uncovered(segments, dict(positions), len(arrivals))
    return place(0)


def _segment_slots(
    segment: Segment,
    start: int,
    global_stations: dict[int, str],
) -> dict[int, str] | None:
    """段在共同走法中逐站占位；与既有段同位置站号不一致时返回 None。"""
    slots: dict[int, str] = {}
    for offset, station in enumerate(segment.stations):
        position = start + offset
        existing = global_stations.get(position)
        if existing is not None and existing != station:
            return None
        slots[position] = station
    return slots


def _segment_starts(
    segment: Segment,
    landings: dict[int, tuple[int, ...]],
    positions: dict[int, int],
    capacity: int,
) -> tuple[int, ...]:
    """段起点候选：若段端锚点序数已固定，起点由其全局位置唯一反推。"""
    anchor = segment.from_ordinal
    if anchor in positions:
        return (positions[anchor],)
    if anchor == 0:
        return (0,)
    return tuple(range(capacity + 1))


def _finish_uncovered(
    segments: tuple[Segment, ...],
    positions: dict[int, int],
    ordinal_count: int,
) -> bool:
    """为尚未赋值的原确认序数补齐严格递增、未覆盖相邻差 1 的位置。"""
    def fill(ordinal: int) -> bool:
        if ordinal == ordinal_count:
            return True
        if ordinal in positions:
            if positions[ordinal] <= positions[ordinal - 1]:
                return False
            if not _covered_together(segments, ordinal - 1, ordinal) and \
                    positions[ordinal] != positions[ordinal - 1] + 1:
                return False
            return fill(ordinal + 1)
        if _covered_together(segments, ordinal - 1, ordinal):
            return False  # 被覆盖的序数应已由所属段赋值。
        positions[ordinal] = positions[ordinal - 1] + 1
        if fill(ordinal + 1):
            return True
        del positions[ordinal]
        return False

    return fill(1)


def _fit_segment(
    segment: Segment,
    landings: dict[int, tuple[int, ...]],
    start: int,
    positions: dict[int, int],
):
    """在给定段起点下，逐组产出段内覆盖序数互不冲突的全局位置赋值。

    已被其他段固定的序数必须落在同一位置；内部序数的多个同名落点逐一回溯。
    """
    ordinals = range(segment.from_ordinal, segment.to_ordinal + 1)
    chosen: dict[int, int] = {}

    def fit(ordinal_iter, last_position: int):
        ordinal = next(ordinal_iter, None)
        if ordinal is None:
            yield dict(chosen)
            return
        options = tuple(start + offset for offset in landings[ordinal])
        fixed = positions.get(ordinal)
        if fixed is not None:
            if fixed in options and fixed > last_position:
                chosen[ordinal] = fixed
                yield from fit(ordinal_iter, fixed)
                del chosen[ordinal]
            return
        for position in options:
            if position <= last_position:
                continue
            chosen[ordinal] = position
            yield from fit(ordinal_iter, position)
            del chosen[ordinal]

    yield from fit(iter(ordinals), -1)


def _covered_together(segments: tuple[Segment, ...], left: int, right: int) -> bool:
    return any(
        segment.from_ordinal <= left and right <= segment.to_ordinal for segment in segments
    )


def review_slip(
    slip: Slip,
    arrivals: tuple[str, ...],
    outgoing: dict[str, dict[str, int]],
    approved: tuple[Segment, ...],
) -> Review:
    candidates, truncated = build_instances(outgoing, slip, arrivals)
    feasible: list[Instance] = []
    for instance in candidates:
        candidate_segment = Segment(slip.from_ordinal, slip.to_ordinal, instance.stations)
        if jointly_feasible(arrivals, (*approved, candidate_segment)):
            feasible.append(instance)
    if not feasible:
        return Review(slip, RESULT_NONE, (), False)
    result = RESULT_UNIQUE if len(feasible) == 1 and not truncated else RESULT_MULTIPLE
    return Review(slip, result, tuple(feasible), truncated)


def check_approval(
    slip: Slip,
    instance: Instance,
    arrivals: tuple[str, ...],
    outgoing: dict[str, dict[str, int]],
    approved: tuple[Segment, ...],
) -> tuple[bool, Review]:
    """批准时按当前批准集合重新核对旧表单所选实例，并回显纸单当前结论。"""
    current = review_slip(slip, arrivals, outgoing, approved)
    chosen = Segment(slip.from_ordinal, slip.to_ordinal, instance.stations)
    valid = (
        instance.hops == slip.hops
        and _legal_walk(outgoing, instance.stations)
        and _positions_valid(instance, slip)
        and jointly_feasible(arrivals, (*approved, chosen))
    )
    return valid, current


def _legal_walk(outgoing: dict[str, dict[str, int]], stations: tuple[str, ...]) -> bool:
    return all(target in outgoing.get(source, {}) for source, target in zip(stations, stations[1:]))


def _positions_valid(instance: Instance, slip: Slip) -> bool:
    if len(instance.positions) != len(slip.marks):
        return False
    upper = len(instance.stations) - 1
    previous = 0
    for position, mark in zip(instance.positions, slip.marks):
        if not previous < position < upper or instance.stations[position] != mark:
            return False
        previous = position
    return True


def approved_segments(supplements) -> tuple[Segment, ...]:
    return tuple(
        Segment(item.from_ordinal, item.to_ordinal, item.stations) for item in supplements
    )
