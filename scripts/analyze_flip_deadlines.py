# SPDX-License-Identifier: GPL-2.0-or-later
"""Locate missed video-out polls on each recorded game flip's own timeline."""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path

from analyze_timing import stats


CHAIN = ('flip_eop_register', 'flip_request', 'flip_ready', 'flip_consume',
         'flip_present_return', 'flip_done')
WINDOWS = ((0, 2), (2, 4), (4, 8), (8, 12), (0, 12), (12, 25))
SECOND = 10**9


def stage_at(poll, registered, request, ready):
    if poll < registered:
        return 'before_registration'
    if poll < request:
        return 'registered_before_request'
    if poll < ready:
        return 'request_before_ready'
    # The poll stamp is emitted after the queue mutex has been released.
    return 'queue_observation_boundary'


def slice_budget(slices, left, right):
    if right < left:
        raise ValueError('Flip request order differs from FIFO consumption')
    totals = [0, 0]
    index = bisect_right(slices, left, key=lambda row: row[1])
    while index < len(slices):
        start, end, queue = slices[index]
        if start >= right:
            break
        totals[queue != 0] += min(end, right) - max(start, left)
        index += 1
    return totals


def command_gap(slices, register, callback):
    """Split CP time from flip registration until the IRQ callback.

    The callback is signaled on the command processor before PatchedFlip returns,
    so it marks arrival at that packet. Queue 0 is graphics. A callback exactly on
    a shared endpoint belongs to the earlier slice.
    """
    if callback < register:
        raise ValueError('Flip callback precedes its registration')
    gfx = other = gfx_slices = other_slices = longest = 0
    first = owner = None
    index = bisect_right(slices, register, key=lambda row: row[1])
    while index < len(slices):
        start, end, queue = slices[index]
        if start > callback:
            break
        if end > register:
            overlap = min(end, callback) - max(start, register)
            owns = queue == 0 and start <= callback <= end
            if overlap > 0 or owns:
                if queue == 0:
                    gfx += max(0, overlap)
                    if overlap > 0:
                        gfx_slices += 1
                        longest = max(longest, end - start)
                    if first is None:
                        first = start
                    if owns:
                        if owner is not None and not (owner[1] == start == callback):
                            raise ValueError('Two graphics slices contain the flip callback')
                        if owner is None or start < owner[0]:
                            owner = (start, end)
                elif overlap > 0:
                    other += overlap
                    other_slices += 1
        index += 1
    return dict(gfx_ns=gfx, other_ns=other, gfx_slices=gfx_slices, other_slices=other_slices,
                longest_gfx_ns=longest,
                wakeup_ns=None if first is None else max(0, first - register),
                packet_ns=None if owner is None else callback - owner[0])


def registered_callback_gaps(records, flips, callbacks, slices):
    """Frames whose missed poll was after registration and before the flip IRQ."""
    rows = []
    missing = 0
    for record in records:
        if not 0 <= record['offset_ns'] < 12 * SECOND:
            continue
        if not any(item['stage'] == 'registered_before_request' for item in record['empty']):
            continue
        register = flips[record['flip']]['flip_eop_register'][0]
        callback = callbacks.get(record['flip'])
        if callback is None or callback < register:
            missing += 1
            continue
        gap = command_gap(slices, register, callback)
        if gap['wakeup_ns'] is None or gap['packet_ns'] is None:
            missing += 1
            continue
        gap['register_to_callback_ns'] = callback - register
        rows.append(gap)

    def counts(key):
        values = sorted(row[key] for row in rows)
        return dict(count=len(values), mean=(sum(values) / len(values) if values else 0),
                    p50=(values[math.ceil(len(values) * .50) - 1] if values else 0),
                    max=values[-1] if values else 0)

    return dict(frames=len(rows), missing=missing,
                register_to_callback=stats(row['register_to_callback_ns'] for row in rows),
                graphics=stats(row['gfx_ns'] for row in rows),
                other_queues=stats(row['other_ns'] for row in rows),
                wakeup=stats(row['wakeup_ns'] for row in rows),
                packet_offset=stats(row['packet_ns'] for row in rows),
                longest_graphics_slice=stats(row['longest_gfx_ns'] for row in rows),
                graphics_slices=counts('gfx_slices'),
                other_slices=counts('other_slices'))


def _registered_before_callback(records):
    return [record for record in records
            if 0 <= record['offset_ns'] < 12 * SECOND and any(
                item['stage'] == 'registered_before_request' for item in record['empty'])]


def graphics_slice_accounts(records, flips, callbacks, gfx_slices, accounts):
    """Sum draw and in-slice wait time for graphics slices overlapping the flip gap.

    Yielded waits are outside the slice and are not in these totals. The whole slice
    is counted when it overlaps the gap, including a short tail after the callback.
    ``other`` is the slice duration minus draw and wait; a negative value means the
    scoped clocks crossed the slice boundary.
    """
    draw_ns, wait_ns, other_ns, draw_count, wait_count = [], [], [], [], []
    incomplete = negative = 0
    for record in _registered_before_callback(records):
        register = flips[record['flip']]['flip_eop_register'][0]
        callback = callbacks.get(record['flip'])
        if callback is None or callback < register:
            incomplete += 1
            continue
        totals = [0, 0, 0, 0, 0]
        bad = False
        for start, end, ident in gfx_slices:
            if start >= callback or end <= register:
                continue
            row = accounts.get(ident)
            if row is None:
                bad = True
                break
            draw, wait, draws, waits = row
            remainder = (end - start) - draw - wait
            if remainder < 0:
                negative += 1
            totals[0] += draw
            totals[1] += wait
            totals[2] += remainder
            totals[3] += draws
            totals[4] += waits
        if bad:
            incomplete += 1
            continue
        draw_ns.append(totals[0])
        wait_ns.append(totals[1])
        other_ns.append(totals[2])
        draw_count.append(totals[3])
        wait_count.append(totals[4])

    def counted(values):
        values = sorted(values)
        return dict(count=len(values), mean=(sum(values) / len(values) if values else 0),
                    p50=(values[math.ceil(len(values) * .50) - 1] if values else 0),
                    max=values[-1] if values else 0)

    return dict(frames=len(draw_ns), incomplete=incomplete, negative_slices=negative,
                draw=stats(draw_ns), wait=stats(wait_ns), other=stats(other_ns),
                draws=counted(draw_count), waits=counted(wait_count))


PHASES = ('prelude', 'pipeline', 'state', 'resources', 'attachments', 'descriptors',
          'rendering', 'draw_tail')


def graphics_bind_split(records, flips, callbacks, gfx_slices, splits):
    """Sum buffer binding, texture binding and DMA inside the resources phase."""
    buffers, textures, dma = [], [], []
    incomplete = 0
    for record in _registered_before_callback(records):
        register = flips[record['flip']]['flip_eop_register'][0]
        callback = callbacks.get(record['flip'])
        if callback is None or callback < register:
            incomplete += 1
            continue
        totals = [0, 0, 0]
        bad = False
        for start, end, ident in gfx_slices:
            if start >= callback or end <= register:
                continue
            row = splits.get(ident)
            if row is None:
                bad = True
                break
            totals[0] += row[0]
            totals[1] += row[1]
            totals[2] += row[2]
        if bad:
            incomplete += 1
            continue
        buffers.append(totals[0])
        textures.append(totals[1])
        dma.append(totals[2])
    return dict(frames=len(buffers), incomplete=incomplete, buffers=stats(buffers),
                textures=stats(textures), dma=stats(dma))


def graphics_draw_phases(records, flips, callbacks, gfx_slices, phases_lo, phases_hi,
                         phase_counts):
    """Sum the eight draw phases on graphics slices that overlap the flip gap."""
    columns = [[] for _ in PHASES]
    direct, indirect = [], []
    incomplete = 0
    for record in _registered_before_callback(records):
        register = flips[record['flip']]['flip_eop_register'][0]
        callback = callbacks.get(record['flip'])
        if callback is None or callback < register:
            incomplete += 1
            continue
        totals = [0] * 8
        counts = [0, 0]
        bad = False
        for start, end, ident in gfx_slices:
            if start >= callback or end <= register:
                continue
            lo, hi, counted = phases_lo.get(ident), phases_hi.get(ident), phase_counts.get(ident)
            if lo is None or hi is None or counted is None:
                bad = True
                break
            for index, value in enumerate(lo + hi):
                totals[index] += value
            counts[0] += counted[0]
            counts[1] += counted[1]
        if bad:
            incomplete += 1
            continue
        for index, value in enumerate(totals):
            columns[index].append(value)
        direct.append(counts[0])
        indirect.append(counts[1])

    def counted(values):
        values = sorted(values)
        return dict(count=len(values), mean=(sum(values) / len(values) if values else 0),
                    p50=(values[math.ceil(len(values) * .50) - 1] if values else 0),
                    max=values[-1] if values else 0)

    return dict(frames=len(direct), incomplete=incomplete,
                phases={name: stats(column) for name, column in zip(PHASES, columns)},
                direct=counted(direct), indirect=counted(indirect))


def registration_reads(gap, flips, reads, returns, dependencies, workload, bounds):
    end, thread, _ = flips[gap['flip']]['flip_eop_register']
    start = end - gap['register_gap_ns']
    rows = []
    for ident, (begin, caller, addr, site) in reads.items():
        if caller != thread or not start <= begin < end:
            continue
        finish, return_thread = returns[ident]
        if return_thread != caller or not begin <= finish <= end:
            raise ValueError('Read crosses a same-thread flip registration')
        row = dict(id=ident, address=hex(addr), site=hex(site), duration_ns=finish-begin)
        submissions = []
        for key in sorted(dependencies.get(ident, ())):
            if key not in workload or key not in bounds:
                continue
            draws, dispatches = workload[key]
            matched = [bounds[k] for k, (d, c) in workload.items()
                       if k != key and k in bounds and k[0] == key[0] and
                       c == dispatches and 9 * draws <= 10 * d <= 11 * draws]
            submissions.append(dict(queue=key[0], tick=key[1], draws=draws, dispatches=dispatches,
                                    envelope_ns=bounds[key], peer_envelopes=stats(matched)))
        row['declared_dependency_submissions'] = submissions
        rows.append(row)
    rows.sort(key=lambda r: r['duration_ns'], reverse=True)
    return dict(frame=gap['frame'], flip=gap['flip'], gap_ns=end-start, count=len(rows),
                longest_reads=rows[:3])


def analyze(session, frame_window=None):
    def metadata(name):
        return json.loads((session / name).read_text(encoding='utf-8-sig'))

    meta = metadata('path-trace.json')
    if not meta['complete'] or meta['dropped'] or meta['cutoff_publishers'] or meta['io_failed']:
        raise ValueError('Incomplete trace')
    release, = (r['release'] for r in metadata('super-rounds.json') if r.get('release'))
    anchor = meta['start']
    origin = (anchor['ns_before'] + anchor['ns_after']) // 2
    origin += (release['qpc_after'] - anchor['qpc']) * SECOND // anchor['frequency']
    with (session / 'frames.csv').open(encoding='utf-8-sig', newline='') as stream:
        frames = {int(r['frame']): (int(r['elapsed_ns']), int(r['interval_ns']))
                  for r in csv.DictReader(stream)}
    flips = defaultdict(dict)
    reads, returns, workload, bounds = {}, {}, {}, {}
    dependencies = defaultdict(set)
    polls, samples, slices, callbacks = [], [], [], {}
    gfx_slices, accounts = [], {}
    phases_lo, phases_hi, phase_counts = {}, {}, {}
    bind_splits = {}
    count = 0
    with (session / 'path-trace.csv').open(encoding='utf-8-sig', newline='') as stream:
        for r in csv.DictReader(stream):
            count += 1
            kind = r['event']
            if kind == 'cp_queue_slice':
                start, end, queue = (int(r[k]) for k in ('a', 'b', 'c'))
                slices.append((start, end, queue))
                if queue == 0:
                    gfx_slices.append((start, end, int(r['id'])))
            elif kind == 'cp_gfx_slice_account':
                ident = int(r['id'])
                if ident in accounts:
                    raise ValueError(f'Duplicate graphics slice account {ident}')
                accounts[ident] = tuple(int(r[k]) for k in ('a', 'b', 'c', 'd'))
            elif kind == 'cp_gfx_draw_phases':
                ident = int(r['id'])
                if ident in phases_lo:
                    raise ValueError(f'Duplicate draw phases {ident}')
                phases_lo[ident] = tuple(int(r[k]) for k in ('a', 'b', 'c', 'd'))
            elif kind == 'cp_gfx_draw_phases_hi':
                ident = int(r['id'])
                if ident in phases_hi:
                    raise ValueError(f'Duplicate draw phase tail {ident}')
                phases_hi[ident] = tuple(int(r[k]) for k in ('a', 'b', 'c', 'd'))
            elif kind == 'cp_gfx_draw_phase_counts':
                ident = int(r['id'])
                if ident in phase_counts:
                    raise ValueError(f'Duplicate draw phase counts {ident}')
                phase_counts[ident] = (int(r['a']), int(r['b']))
            elif kind == 'cp_gfx_bind_split':
                ident = int(r['id'])
                if ident in bind_splits:
                    raise ValueError(f'Duplicate bind split {ident}')
                bind_splits[ident] = tuple(int(r[k]) for k in ('a', 'b', 'c'))
            elif kind in CHAIN:
                chain = flips[int(r['id'])]
                if kind in chain:
                    raise ValueError(f'Duplicate {kind} for flip {r["id"]}')
                chain[kind] = (int(r['ns']), int(r['thread']), int(r['seq']))
            elif kind == 'flip_poll':
                polls.append(tuple(int(r[k]) for k in ('ns', 'a', 'b', 'c', 'thread', 'seq')))
            elif kind == 'flip_irq_callback':
                ident = int(r['id'])
                if ident in callbacks:
                    raise ValueError(f'Duplicate flip IRQ callback {ident}')
                callbacks[ident] = int(r['ns'])
            elif kind == 'frame_sample':
                sample = tuple(int(r[k]) for k in ('ns', 'a', 'b', 'c', 'd', 'thread', 'seq'))
                if frames.get(sample[1]) != (sample[4], sample[3]):
                    raise ValueError('Frame index or timing differs from frames.csv')
                samples.append(sample)
            elif kind == 'read_request':
                reads[int(r['id'])] = tuple(int(r[k]) for k in ('ns', 'thread', 'a', 'c'))
            elif kind == 'read_return':
                returns[int(r['id'])] = int(r['ns']), int(r['thread'])
            elif kind == 'read_dependencies':
                for queue, tick in enumerate((int(r['a']), int(r['b']))):
                    if tick:
                        dependencies[int(r['id'])].add((queue, tick))
            elif kind in ('gpu_session_bounds', 'gpu_session_workload'):
                key = int(r['d']), int(r['a'])
                begin, end = int(r['b']), int(r['c'])
                table = bounds if kind == 'gpu_session_bounds' else workload
                if key in table:
                    raise ValueError(f'Duplicate {kind} for {key}')
                if kind == 'gpu_session_bounds' and end < begin:
                    raise ValueError('Negative device interval')
                table[key] = end-begin if kind == 'gpu_session_bounds' else (begin, end)
    if count != meta['events'] or not slices or not samples or not polls:
        raise ValueError('Missing full-chain trace data')
    slices.sort()
    if any(a > b for a, b, _ in slices) or any(
            x[1] > y[0] for x, y in zip(slices, slices[1:])):
        raise ValueError('Invalid or overlapping CP slices')
    samples.sort()
    polls.sort()
    records = []
    empty = []
    prior = None
    for poll, vblank, ident, rate, thread, poll_seq in polls:
        if not ident:
            empty.append(poll)
            continue
        chain = flips[ident]
        if not all(k in chain for k in CHAIN):
            if origin <= poll < origin + 25 * SECOND:
                raise ValueError('Incomplete flip chain inside measurement')
            prior, empty = None, []
            continue
        register, request, ready, consume, returned, done = (chain[k][0] for k in CHAIN)
        if not register <= request <= ready <= poll <= consume <= returned <= done:
            raise ValueError('Out-of-order flip events')
        i = bisect_right(samples, consume - 1, key=lambda row: row[0])
        if i == len(samples):
            raise ValueError('Missing sample inside present')
        _, frame, stamp, interval, _, sample_thread, sample_seq = samples[i]
        if not (thread == sample_thread == chain['flip_consume'][1] == chain['flip_present_return'][1]
                and poll_seq < chain['flip_consume'][2] < sample_seq < chain['flip_present_return'][2]
                and consume <= stamp <= returned):
            raise ValueError('Sample outside the presenting thread call')
        if prior and origin <= stamp < origin + 25 * SECOND:
            old_frame, old_stamp, old_req, old_register, old_blank, old_thread = prior
            if (frame != old_frame + 1 or interval != stamp - old_stamp or rate != 0
                    or vblank - old_blank != len(empty) + 1
                    or old_thread != chain['flip_eop_register'][1] or old_register > register):
                raise ValueError('Missing game frame or nonconsecutive 60 Hz poll sequence')
            gfx, asc = slice_budget(slices, old_req, request)
            records.append(dict(frame=frame, flip=ident, offset_ns=stamp-origin,
                                interval_ns=interval, register_gap_ns=register-old_register,
                                request_gap_ns=request-old_req, gfx_slice_ns=gfx, asc_slice_ns=asc,
                                request_to_ready_ns=ready-request, present_ns=returned-consume,
                                empty=[dict(stage=stage_at(t, register, request, ready),
                                            to_ready_ns=ready-t) for t in empty]))
        prior = (frame, stamp, request, register, vblank, chain['flip_eop_register'][1])
        empty = []
    windows = {}
    for lo, hi in WINDOWS:
        start, end = origin + lo * SECOND, origin + hi * SECOND
        if not samples[0][2] < start < end <= samples[-1][2]:
            raise ValueError(f'Trace does not cover {lo} to {hi} seconds')
        rows = [r for r in records if lo * SECOND <= r['offset_ns'] < hi * SECOND]
        expected = [s[1] for s in samples if start <= s[2] < end]
        if not rows or [r['frame'] for r in rows] != expected:
            raise ValueError('Window contains unjoined frame samples')
        failed = [r for r in rows if r['interval_ns'] * 45 > SECOND]
        misses = [m for r in rows for m in r['empty']]
        windows[f'{lo}:{hi}'] = dict(
            frames=len(rows), over_budget=len(failed),
            over_budget_by_empty_polls=dict(Counter(len(r['empty']) for r in failed)),
            empty_poll_stages=dict(Counter(m['stage'] for m in misses)),
            poll_to_ready=stats(m['to_ready_ns'] for m in misses if m['to_ready_ns'] >= 0),
            frame_interval=stats(r['interval_ns'] for r in rows),
            over_budget_intervals={k: stats(r[k] for r in failed) for k in
                                   ('register_gap_ns', 'request_gap_ns', 'gfx_slice_ns',
                                    'asc_slice_ns', 'request_to_ready_ns', 'present_ns')},
            worst=max(rows, key=lambda r: r['interval_ns']))
    longest = max((r for r in records if r['offset_ns'] < 12 * SECOND),
                  key=lambda r: r['register_gap_ns'])
    detail = registration_reads(longest, flips, reads, returns, dependencies, workload, bounds)
    detail['registration_offset_ns'] = flips[longest['flip']]['flip_eop_register'][0] - origin
    result = dict(session=session.name, events=count, release_ns=origin, windows=windows,
                  longest_registration_gap_0_12=detail)
    if callbacks:
        result['registered_callback_gap_0_12'] = registered_callback_gaps(
            records, flips, callbacks, slices)
    if accounts:
        result['graphics_slice_account_0_12'] = graphics_slice_accounts(
            records, flips, callbacks, gfx_slices, accounts)
    if phases_lo:
        result['graphics_draw_phases_0_12'] = graphics_draw_phases(
            records, flips, callbacks, gfx_slices, phases_lo, phases_hi, phase_counts)
    if bind_splits:
        result['graphics_bind_split_0_12'] = graphics_bind_split(
            records, flips, callbacks, gfx_slices, bind_splits)
    if frame_window is not None:
        first, last = frame_window
        base = release['frame_count']
        selected = [dict(r, relative_frame=r['frame'] - base) for r in records
                    if first <= r['frame'] - base <= last]
        if first > last or len(selected) != last - first + 1 or any(
                r['relative_frame'] != first + i for i, r in enumerate(selected)):
            raise ValueError('Frame window is reversed or not fully covered by joined records')
        result['selected_frames'] = selected
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('session', type=Path)
    parser.add_argument('--frame-window', nargs=2, type=int, metavar=('FIRST', 'LAST'),
                        help='Include joined frames at inclusive offsets from the release receipt')
    args = parser.parse_args()
    print(json.dumps(analyze(args.session, args.frame_window), indent=2))
