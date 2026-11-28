"""Read-only sampled direct-draw CPU preparation budget. Never launches tools or the game."""
import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path

from analyze_super_batch import analyze as analyze_session, load
from analyze_timing import FIELDS
from project_paths import ROOT


PHASES = ("prelude", "pipeline_selection", "render_state", "resources",
          "attachments_vertex_index_barriers", "flat_upload_descriptors",
          "dynamic_state_rendering", "draw_record_and_retire")
KINDS = ("draw_prep_slice", "draw_prep_phases_0", "draw_prep_phases_1",
         "draw_prep_resources", "draw_prep_buffer_detail", "draw_prep_identity")
KINDS_V2 = ("draw_prep_slice", "draw_prep_phase", "draw_prep_identity")


def sampling_target(ordinal):
    """Mirror the unsigned native rotating nine-block sampling schedule."""
    mask = 2**64 - 1
    block = ordinal // 256
    selected = ((block * 0x9e3779b97f4a7c15) & mask) >> 56
    group = block // 9
    rotation = (((group * 0xd1342543de82ef95) & mask) >> 56) % 9
    target = ((block % 9) * (2 if group & 1 else 4) + rotation) % 9
    return selected, target


def decode_sample_v2(events):
    if len(events) != 3 or Counter(e['event'] for e in events) != Counter(KINDS_V2):
        raise ValueError('Incomplete or duplicated single-phase sample')
    if any(type(e[k]) is not int or not 0 <= e[k] < 2**64
           for e in events for k in ('thread', 'ns', 'id', 'a', 'b', 'c', 'd')):
        raise ValueError('Invalid unsigned single-phase field')
    if len({e['thread'] for e in events}) != 1 or len({e['id'] for e in events}) != 1 or not events[0]['id']:
        raise ValueError('Single-phase sample crossed producer threads or IDs')
    rows = {e['event']: e for e in events}
    whole, phase, identity = (rows[k] for k in KINDS_V2)
    begin, end, ordinal, flags = (whole[k] for k in 'abcd')
    selected, target = sampling_target(ordinal)
    if (flags >> 32 != 256 or flags & 0xffffffff not in (target, target | 256) or
            ordinal % 256 != selected or end < begin or end > min(e['ns'] for e in events)):
        raise ValueError('Invalid interval or deterministic phase sampling schedule')
    a, b, actual, reached = (phase[k] for k in 'abcd')
    if (actual != target or reached not in (0, 1) or not begin <= a <= b <= end or
            (not reached and (a != end or b != end)) or
            (target == 8 and (not reached or a != begin or b != end)) or identity['d'] not in (0, 1)):
        raise ValueError('Phase is outside its enclosing draw or has invalid reachability')
    return dict(begin=begin, end=end, ordinal=ordinal, thread=whole['thread'],
                recorded=bool(flags & 256), target=target, reached=bool(reached),
                measured_ns=b-a, total_ns=end-begin,
                vs=identity['a'], ps=identity['b'], indexed=bool(identity['d']))


def summarize_v2(samples, eop_count):
    if not samples or eop_count <= 0:
        raise ValueError('Missing single-phase samples or EOP intervals')
    targets = {i: [s for s in samples if s['target'] == i] for i in range(9)}
    if any(not rows for rows in targets.values()):
        raise ValueError('Window is missing a phase or the independent whole-draw control')
    scale = 256 * 9 / eop_count / 1e6
    estimate, largest_samples = {}, {}
    for i, name in enumerate(PHASES):
        durations = [s['measured_ns'] for s in targets[i]]
        total = sum(durations)
        largest = max(durations)
        estimate[name] = total * scale
        largest_samples[name] = dict(max_us=largest / 1000, share=largest / total if total else None)
    control = sum(s['measured_ns'] for s in targets[8]) * scale
    groups = defaultdict(dict)
    for s in samples:
        group = groups[s['ordinal'] // (256 * 9)]
        if s['target'] in group:
            raise ValueError('Duplicated target in a nine-block sampling group')
        group[s['target']] = s
    balanced = [g for g in groups.values() if len(g) == 9]
    balanced_phase = sum(sum(g[i]['measured_ns'] for i in range(8)) for g in balanced)
    balanced_whole = sum(g[8]['measured_ns'] for g in balanced)
    largest = []
    shaders = defaultdict(list)
    for s in targets[8]:
        shaders[s['vs'], s['ps']].append(s)
    for (vs, ps), rows in shaders.items():
        largest.append(dict(vs=hex(vs), ps=hex(ps), whole_control_samples=len(rows),
                            estimated_cpu_ms_per_eop=sum(s['measured_ns'] for s in rows) * scale))
    largest.sort(key=lambda row: row['estimated_cpu_ms_per_eop'], reverse=True)
    return dict(samples=len(samples), recorded_samples=sum(s['recorded'] for s in samples),
                complete_eop_intervals=eop_count, samples_per_target={i: len(r) for i, r in targets.items()},
                estimated_direct_draw_cpu_ms_per_eop=control,
                estimated_phase_cpu_ms_per_eop=estimate,
                largest_phase_sample=largest_samples,
                phase_sum_to_whole_control_ratio=sum(estimate.values()) / control if control else None,
                balanced_nine_block_groups=len(balanced),
                balanced_phase_sum_to_whole_ratio=balanced_phase/balanced_whole if balanced_whole else None,
                largest_shader_pairs=largest[:16])


def decode_sample(events):
    if len(events) != 6 or Counter(e["event"] for e in events) != Counter(KINDS):
        raise ValueError("Incomplete or duplicated draw sample")
    if any(type(e[k]) is not int or not 0 <= e[k] < 2**64
           for e in events for k in ("thread", "ns", "id", "a", "b", "c", "d")):
        raise ValueError("Invalid unsigned draw sample field")
    by_kind = {e["event"]: e for e in events}
    threads = {e["thread"] for e in events}
    identifiers = {e["id"] for e in events}
    if len(threads) != 1 or len(identifiers) != 1 or 0 in identifiers:
        raise ValueError("Draw sample crossed producer threads or IDs")
    whole = by_kind["draw_prep_slice"]
    begin, end, ordinal, flags = (whole[k] for k in "abcd")
    if end < begin or end > whole["ns"] or flags >> 32 != 256 or flags & 0xffffffff not in (0, 1):
        raise ValueError("Invalid draw interval or sampling weight")
    phases = [by_kind[kind][key] for kind in KINDS[1:3] for key in "abcd"]
    resources = by_kind["draw_prep_resources"]
    detail = by_kind["draw_prep_buffer_detail"]
    if (sum(phases) != end - begin or resources["a"] + resources["b"] > phases[3] or
            detail["d"] > resources["a"] or sum(detail[k] for k in "abc") > detail["d"]):
        raise ValueError("Draw phases overlap or do not partition their enclosing CPU interval")
    identity = by_kind["draw_prep_identity"]
    if identity["d"] not in (0, 1):
        raise ValueError("Invalid indexed-draw identity")
    return dict(begin=begin, end=end, ordinal=ordinal, thread=whole["thread"],
                recorded=bool(flags & 1), phases=dict(zip(PHASES, phases)),
                total_ns=end-begin, buffers_ns=resources["a"], textures_ns=resources["b"],
                buffer_descriptors=resources["c"], texture_descriptors=resources["d"],
                buffer_detail=dict(zip(("obtain", "image_invalidation", "hazard_query", "full_bind"),
                                       (detail[k] for k in "abcd"))),
                vs=identity["a"], ps=identity["b"], indexed=bool(identity["d"]))


def summarize(samples, eop_count):
    if not samples or eop_count <= 0:
        raise ValueError("No sampled direct draws or complete EOP intervals")
    scale = 256 / eop_count / 1e6
    estimated = {key: sum(s["phases"][key] for s in samples) * scale for key in PHASES}
    resources = {key: sum(s[key] for s in samples) * scale for key in ("buffers_ns", "textures_ns")}
    detail = {key: sum(s["buffer_detail"][key] for s in samples) * scale
              for key in samples[0]["buffer_detail"]}
    shaders = defaultdict(list)
    for sample in samples:
        shaders[(sample["vs"], sample["ps"])].append(sample)
    largest = []
    for (vs, ps), rows in shaders.items():
        largest.append(dict(vs=hex(vs), ps=hex(ps), samples=len(rows),
                            estimated_cpu_ms_per_eop=sum(s["total_ns"] for s in rows) * scale,
                            mean_us_per_sample=sum(s["total_ns"] for s in rows) / len(rows) / 1e3))
    largest.sort(key=lambda row: row["estimated_cpu_ms_per_eop"], reverse=True)
    return dict(samples=len(samples), recorded_samples=sum(s["recorded"] for s in samples),
                complete_eop_intervals=eop_count,
                estimated_direct_draw_cpu_ms_per_eop=sum(estimated.values()),
                estimated_phase_cpu_ms_per_eop=estimated,
                inclusive_resource_cpu_ms_per_eop=resources,
                inclusive_buffer_detail_cpu_ms_per_eop=detail,
                mean_us_per_direct_draw=sum(s["total_ns"] for s in samples) / len(samples) / 1e3,
                mean_buffer_descriptors=sum(s["buffer_descriptors"] for s in samples) / len(samples),
                mean_texture_descriptors=sum(s["texture_descriptors"] for s in samples) / len(samples),
                largest_shader_pairs=largest[:16])


def verify_draw_path(cycle, pool):
    for phase in ("before", "after"):
        point = cycle[phase]
        if pool:
            if (point.get("feedback_arena_pool_group_records") != 2048 or
                    point.get("feedback_arena_pool_stride") != 256 or
                    point.get("feedback_arena_pool_capacity") != 2048 or
                    point.get("feedback_arena_pool_overflows") != [0, 0] or
                    len(point.get("feedback_arena_pool_moves", [])) != 2 or
                    not all(v > 0 for v in point["feedback_arena_pool_moves"])):
                raise ValueError("Compact pool geometry/capacity/use was not verified")
        elif (cycle.get("variant") != "baseline" or point.get("compute_barrier_scope") is not False or
              point.get("feedback_arena_pool_group_records") != 0 or
              point.get("feedback_arena_pool_moves") != [0, 0]):
            raise ValueError("Default draw path was not verified")


def analyze(session):
    summary = analyze_session(session)
    launch, preflight, meta = (load(session / name) for name in
                              ("launch.json", "preflight.json", "path-trace.json"))
    cycle, = load(session / "super-rounds.json")
    trial, = summary["trials"]
    request = load(ROOT / launch["super_capture_batch"] / "capture.json")
    pool = request.get("candidate") == "feedback-arena-pool"
    if (not launch.get("super_capture") or (ROOT / request["session"]).resolve() != session.resolve() or
            request.get("status") != "collected" or not request.get("critical_capture") or
            not request.get("draw_prep_audit") or request.get("normal_rendering") is not pool or
            request.get("experiment") != "none" or request.get("candidate") not in ("none", "feedback-arena-pool") or
            request.get("candidate_baseline") is not False or
            request.get("rounds_per_profile") != 1 or request.get("profiles") != ["lightweight"]):
        raise ValueError("Expected the matching owned one-release draw-audit batch")
    if (not summary.get("complete") or summary.get("exit_code") != 0 or
            launch.get("source_game_written") or launch.get("progress_published") or
            not launch.get("draw_prep_audit") or
            launch.get("feedback_arena_pool_candidate") is not pool or
            preflight["runtime_sha256"] != launch["runtime_sha256"] or
            preflight["game_sha256"] != launch["game_sha256"] or
            trial.get("status") != "collected" or not trial.get("warm") or
            not trial.get("meter_consumed") or trial.get("kind") != "measurement" or
            (trial["requested_tuning"] and not trial.get("tuning_verified")) or
            any(trial.get("compile_delta", {}).values()) or
            (pool and trial["requested_tuning"].get("compute_barrier_scope") != 1)):
        raise ValueError("Expected a pinned, complete, warm draw diagnostic with matching tuning")
    protocol = meta.get('draw_prep_protocol', 1)
    if protocol not in (1, 2):
        raise ValueError('Unknown draw diagnostic protocol')
    kinds = KINDS_V2 if protocol == 2 else KINDS
    decode = decode_sample_v2 if protocol == 2 else decode_sample
    aggregate = summarize_v2 if protocol == 2 else summarize
    if (not meta.get("complete") or any(meta.get(k, True) for k in
            ("dropped", "io_failed", "cutoff_publishers", "draw_prep_cap_hit")) or
            not meta.get("draw_prep_audit") or meta.get("draw_prep_sample_period") != 256 or
            meta.get("draw_prep_sample_cap") != 65536):
        raise ValueError("Draw audit is missing, incomplete or over its budget")
    verify_draw_path(cycle, pool)
    clock = meta["start"]
    origin = (clock["ns_before"] + clock["ns_after"]) // 2
    release = origin + (cycle["release"]["qpc_after"] - clock["qpc"]) * 10**9 // clock["frequency"]
    groups, flips, previous = defaultdict(list), defaultdict(list), {}
    dispatches = []
    reuse_hits = []
    vo_waits = []
    split_enabled = meta.get("draw_prep_binding_split_version") == 1
    binding_details = {}
    binding_splits = {}
    command_blocks = defaultdict(list)
    duplicate_samples = []
    dispatch_totals = {}
    graphics_totals = {}
    graphics_paths = defaultdict(dict)
    ranges_enabled = meta.get("draw_prep_graphics_ranges_version") == 1
    graphics_ranges = {}
    large_reads_enabled = meta.get("draw_prep_large_arena_reads_version") == 1
    large_reads = {}
    shader_ids = {}
    obtain_paths = defaultdict(dict)
    first_ns, last_ns, rows = None, None, 0
    with (session / "path-trace.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != FIELDS:
            raise ValueError("Unexpected path-trace schema")
        for rows, raw in enumerate(reader, 1):
            row = {k: int(v) if k != "event" else v for k, v in raw.items()}
            thread, seq, ns = (row[k] for k in ("thread", "seq", "ns"))
            old_seq, old_ns = previous.get(thread, (-1, 0))
            if seq != old_seq + 1 or ns < old_ns or not 0 <= thread < meta["registered_threads"]:
                raise ValueError("Discontinuous producer trace")
            previous[thread] = seq, ns
            first_ns = ns if first_ns is None else min(first_ns, ns)
            last_ns = ns if last_ns is None else max(last_ns, ns)
            if row["event"] == "draw_prep_limit":
                raise ValueError("Draw audit sample budget exhausted")
            if row["event"] in kinds:
                groups[row["id"]].append(row)
            elif row["event"] == "flip_eop_register":
                flips[thread].append(ns)
            elif row["event"] == "draw_prep_buffer_duplicates":
                kind, packed, total, repeated = (row[k] for k in 'abcd')
                calls, duplicates = divmod(packed, 1 << 32)
                if (kind not in (0, 1) or duplicates > calls or repeated > total
                        or (not duplicates and repeated) or (not calls and total)):
                    raise ValueError("Invalid duplicate buffer counters")
                duplicate_samples.append((ns, kind, calls, duplicates, total, repeated))
                if not kind and meta.get("draw_prep_graphics_obtain_version") == 1:
                    key = thread, row["id"]
                    if key in graphics_totals:
                        raise ValueError("Duplicate graphics obtain sample")
                    graphics_totals[key] = ns, calls, total
                if kind and meta.get("draw_prep_obtain_path_version") == 1:
                    key = thread, row["id"]
                    if key in dispatch_totals:
                        raise ValueError("Duplicate dispatch obtain sample")
                    dispatch_totals[key] = ns, calls, total
            elif row["event"] == "draw_prep_dispatch_shader":
                key = thread, row["id"]
                if key in shader_ids:
                    raise ValueError("Duplicate dispatch shader identity")
                shader_ids[key] = row["a"]
            elif row["event"] in ("draw_prep_obtain_path", "draw_prep_graphics_obtain_path"):
                paths = graphics_paths if row["event"] == "draw_prep_graphics_obtain_path" else obtain_paths
                key = thread, row["id"]
                path, calls, total, longest = (row[k] for k in "abcd")
                if (path not in range(7) or calls <= 0 or not 0 <= longest <= total <= calls * longest
                        or path in paths[key]):
                    raise ValueError("Invalid obtain path counters")
                paths[key][path] = calls, total, longest
            elif split_enabled and row["event"] == "draw_prep_buffer_detail":
                key = thread, row["id"]
                if key in binding_details:
                    raise ValueError("Duplicate graphics binding detail")
                binding_details[key] = row["d"]
            elif split_enabled and row["event"] == "draw_prep_binding_split":
                key = thread, row["id"]
                if key in binding_splits:
                    raise ValueError("Duplicate graphics binding split")
                binding_splits[key] = ns, row["a"], row["b"], row["c"], row["d"]
            elif row["event"] == "draw_prep_large_arena_reads":
                key = thread, row["id"]
                if not large_reads_enabled or key in large_reads:
                    raise ValueError("Unexpected or duplicate large arena read sample")
                large_reads[key] = tuple(row[k] for k in "abcd")
            elif row["event"] == "draw_prep_graphics_ranges":
                key = thread, row["id"], row["c"]
                if not ranges_enabled or key in graphics_ranges:
                    raise ValueError("Unexpected or duplicate graphics range")
                graphics_ranges[key] = row["a"], row["b"], row["d"]
            elif row["event"] == "draw_prep_command_block":
                begin, end, draws_ns, count = (row[k] for k in "abcd")
                if not (0 <= begin <= end <= ns and 0 <= draws_ns <= end - begin
                        and 1 <= count <= 256):
                    raise ValueError("Invalid graphics command block")
                command_blocks[thread].append((begin, end, draws_ns, count))
            elif row["event"] == "draw_prep_vo_wait":
                begin, end, service, satisfied = (row[k] for k in "abcd")
                if not (0 <= begin <= end <= ns and 0 <= service <= end - begin
                        and satisfied in (0, 1)):
                    raise ValueError("Invalid video output wait interval")
                vo_waits.append((thread, begin, end, service))
            elif row["event"] == "draw_prep_reuse_hit":
                a, b, c, d = (row[k] for k in 'abcd')
                if not a <= b <= c <= d <= ns:
                    raise ValueError("Invalid graphics reuse hit timestamps")
                reuse_hits.append((thread, a, b, c, d))
            elif row["event"] == "draw_prep_dispatch":
                if not 0 <= row['a'] <= row['b'] <= ns:
                    raise ValueError("Invalid sampled dispatch interval")
                dispatches.append((thread, row['a'], row['b']))
    if rows != meta["events"] or len(flips) != 1:
        raise ValueError("Event count or EOP registration thread mismatch")
    samples, incomplete = [], []
    for ident, events in groups.items():
        if len(events) != len(kinds):
            incomplete.append(dict(id=ident, first_ns=min(e["ns"] for e in events)))
            continue
        samples.append(decode(events))
    samples.sort(key=lambda s: s["begin"])
    if not samples or len({s["thread"] for s in samples}) != 1:
        raise ValueError("Missing samples or multiple direct-draw caller threads")
    draw_blocks = sorted(command_blocks.get(samples[0]["thread"], []))
    if meta.get("draw_prep_command_block_version") == 1 and not draw_blocks:
        raise ValueError("Command block audit recorded no blocks on the direct-draw thread")
    for old, new in zip(samples, samples[1:]):
        if old["end"] > new["begin"] or old["ordinal"] >= new["ordinal"]:
            raise ValueError("Overlapping or nonmonotonic direct draws")
        if new["ordinal"] // 256 != old["ordinal"] // 256 + 1:
            raise ValueError("Missing or duplicated sampling block")
    stamps, = flips.values()
    if stamps != sorted(set(stamps)):
        raise ValueError("Nonmonotonic EOP registration")
    phases = {}
    if binding_details.keys() != binding_splits.keys() or any(
            binding_details[key] != split[3] for key, split in binding_splits.items()):
        raise ValueError("Graphics binding split does not match buffer detail")
    if graphics_paths.keys() - graphics_totals.keys():
        raise ValueError("Unmatched graphics obtain paths")
    for key, (calls, size, elapsed, longest) in large_reads.items():
        parent = graphics_paths.get(key, {}).get(6)
        extent = graphics_ranges.get((*key, 6))
        if (not parent or not extent or not 0 < calls <= parent[0]
                or not calls * ((32 << 20) + 1) <= size <= extent[2]
                or not 0 <= longest <= parent[2] or not longest <= elapsed <= parent[1]
                or elapsed > calls * longest):
            raise ValueError("Large reads inconsistent with arena path totals")
    if ranges_enabled:
        expected = {(*key, path) for key, paths in graphics_paths.items() for path in paths}
        if graphics_ranges.keys() != expected:
            raise ValueError("Graphics ranges do not match obtain paths")
        for key, paths in graphics_paths.items():
            if len({graphics_ranges[(*key, path)][:2] for path in paths}) != 1:
                raise ValueError("Inconsistent shader identity within one graphics sample")
    for key, (_, calls, total) in graphics_totals.items():
        costs = graphics_paths.get(key, {}).values()
        if sum(v[0] for v in costs) != calls or sum(v[1] for v in costs) != total:
            raise ValueError("Graphics obtain paths do not sum to sample totals")
    path_protocol = meta.get("draw_prep_obtain_path_version")
    if path_protocol == 1:
        if shader_ids.keys() - dispatch_totals.keys() or obtain_paths.keys() - shader_ids.keys():
            raise ValueError("Unmatched dispatch path or shader identity")
        for key, (_, calls, total) in dispatch_totals.items():
            costs = obtain_paths.get(key, {}).values()
            if calls != sum(v[0] for v in costs) or total != sum(v[1] for v in costs):
                raise ValueError("Dispatch obtain paths do not sum to sample totals")
    for name, lo, hi in (("baseline", -8, -1), ("early", 0, 3), ("peak", 3, 8),
                          ("late", 8, 12), ("recovery", 12, 25),
                          ("super_2_4", 2, 4), ("super_4_8", 4, 8), ("super_9_12", 9, 12)):
        left, right = release + lo * 10**9, release + hi * 10**9
        pairs = [(a, b) for a, b in zip(stamps, stamps[1:]) if left <= a < b <= right]
        if not pairs or first_ns > left or last_ns < right or any(e["first_ns"] < right for e in incomplete):
            raise ValueError("Incomplete diagnostic phase: " + name)
        window_start, window_end = pairs[0][0], pairs[-1][1]
        selected = [s for s in samples if window_start <= s["begin"] <= s["end"] <= window_end]
        phases[name] = aggregate(selected, len(pairs))
        if split_enabled:
            by_shader = defaultdict(lambda: [0, 0, 0])
            for ns, vs, ps, buffers_ns, textures_ns in binding_splits.values():
                if window_start <= ns < window_end:
                    entry = by_shader[vs, ps]
                    entry[0] += 1
                    entry[1] += buffers_ns
                    entry[2] += textures_ns
            phases[name]["binding_split_by_shader"] = [
                dict(vs=hex(vs), ps=hex(ps), samples=count, buffers_ns=buffers, textures_ns=textures)
                for (vs, ps), (count, buffers, textures) in
                sorted(by_shader.items(), key=lambda item: sum(item[1][1:]), reverse=True)]
        if meta.get("draw_prep_graphics_obtain_version") == 1:
            totals = Counter()
            call_counts = Counter()
            longest_ns = Counter()
            for key, costs in graphics_paths.items():
                if window_start <= graphics_totals[key][0] < window_end:
                    for path, (calls, elapsed, longest) in costs.items():
                        totals[path] += elapsed
                        call_counts[path] += calls
                        longest_ns[path] = max(longest_ns[path], longest)
            phases[name]["graphics_obtain_ms_per_eop"] = {
                path: ns * 1024 / len(pairs) / 1e6 for path, ns in totals.items()}
            phases[name]["graphics_obtain_calls"] = dict(call_counts)
            if large_reads_enabled:
                selected_reads = [values for key, values in large_reads.items()
                                  if window_start <= graphics_totals[key][0] < window_end]
                elapsed = sum(v[2] for v in selected_reads)
                phases[name]["large_arena_reads"] = dict(
                    samples=len(selected_reads), calls=sum(v[0] for v in selected_reads),
                    range_bytes=sum(v[1] for v in selected_reads), obtain_ns=elapsed,
                    max_ns=max((v[3] for v in selected_reads), default=0),
                    share_of_arena_ns=elapsed / totals[6] if totals[6] else None,
                    estimated_ms_per_eop=elapsed * 1024 / len(pairs) / 1e6)
            if ranges_enabled:
                groups = defaultdict(lambda: [0, 0, 0, 0])
                for (thread, ident, path), (vs, ps, size) in graphics_ranges.items():
                    key = thread, ident
                    if window_start <= graphics_totals[key][0] < window_end:
                        calls, elapsed, _ = graphics_paths[key][path]
                        entry = groups[vs, ps, path]
                        entry[0] += 1
                        entry[1] += calls
                        entry[2] += size
                        entry[3] += elapsed
                phases[name]["graphics_ranges_by_shader"] = [
                    dict(vs=hex(vs), ps=hex(ps), path=path, samples=samples_on_path,
                         calls=calls, range_bytes=size, obtain_ns=elapsed)
                    for (vs, ps, path), (samples_on_path, calls, size, elapsed) in
                    sorted(groups.items(), key=lambda item: item[1][3], reverse=True)]
            phases[name]["graphics_obtain_max_ns"] = dict(longest_ns)
        if meta.get("draw_prep_command_block_version") == 1:
            covered = draw_time = other_time = boundary_time = draw_count = 0
            previous_end = window_start
            for begin, end, draws_ns, count in draw_blocks:
                left, right = max(begin, window_start), min(end, window_end)
                if right <= left:
                    continue
                if left < previous_end:
                    raise ValueError("Overlapping graphics command blocks")
                previous_end = right
                covered += right - left
                if left == begin and right == end:
                    draw_count += count
                    draw_time += draws_ns
                    other_time += end - begin - draws_ns
                else:
                    boundary_time += right - left
            phases[name]["command_blocks"] = dict(complete_draws=draw_count,
                complete_draw_ns=draw_time, complete_other_ns=other_time,
                boundary_overlap_ns=boundary_time, uncovered_ns=window_end-window_start-covered)
        if meta.get("draw_prep_vo_wait_version") == 1:
            overlap_ns = service_min_ns = service_max_ns = count = 0
            for thread, begin, end, service in vo_waits:
                if thread != samples[0]["thread"]:
                    continue
                overlap = min(end, window_end) - max(begin, window_start)
                if overlap <= 0:
                    continue
                count += 1
                overlap_ns += overlap
                outside = end - begin - overlap
                service_min_ns += max(0, service - outside)
                service_max_ns += min(overlap, service)
            phases[name]["vo_wait"] = dict(scopes=count, overlap_ns=overlap_ns,
                nested_service_min_ns=service_min_ns, nested_service_max_ns=service_max_ns)
        if path_protocol == 1:
            costs = defaultdict(lambda: [0, 0, 0])
            for key, path_rows in obtain_paths.items():
                ns, count, _ = dispatch_totals[key]
                if window_start <= ns < window_end:
                    for path, (calls, total, longest) in path_rows.items():
                        entry = costs[shader_ids[key], count, path]
                        entry[0] += calls
                        entry[1] += total
                        entry[2] = max(entry[2], longest)
            phases[name]["dispatch_obtain_paths"] = [
                dict(shader=hex(shader), calls_per_dispatch=count, path=path, calls=calls,
                     total_ns=total, max_ns=longest, estimated_ms_per_eop=total * 256 / len(pairs) / 1e6)
                for (shader, count, path), (calls, total, longest) in
                sorted(costs.items(), key=lambda item: item[1][1], reverse=True)]
        if duplicate_samples:
            summary = {}
            for kind, label, weight in ((0, 'draw', 1024), (1, 'dispatch', 256)):
                rows_in_window = [s for s in duplicate_samples
                                  if s[1] == kind and window_start <= s[0] < window_end]
                if rows_in_window:
                    calls, duplicates, total, repeated = map(sum, zip(
                        *(s[2:] for s in rows_in_window)))
                    summary[label] = dict(samples=len(rows_in_window), calls=calls,
                        duplicate_calls=duplicates, commands_without_duplicates=sum(
                            s[3] == 0 for s in rows_in_window), obtain_ns=total,
                        duplicate_ns=repeated, time_share=repeated / total if total else None,
                        estimated_duplicate_ms_per_eop=repeated * weight / len(pairs) / 1e6)
            phases[name]['buffer_duplicates'] = summary
        if reuse_hits:
            hits = [(b-a, c-b, d-c) for thread, a, b, c, d in reuse_hits
                    if thread == samples[0]['thread'] and window_start <= a <= d <= window_end]
            phases[name]['reuse_hit_samples'] = len(hits)
            if hits:
                parts = dict(zip(('params_and_flat_refresh', 'specialization_inputs_and_hash',
                                  'vertex_check'), zip(*hits)))
                phases[name]['reuse_hit_mean_ns'] = {
                    key: sum(values) / len(values) for key, values in parts.items()}
                phases[name]['reuse_hit_zero_samples'] = {
                    key: values.count(0) for key, values in parts.items()}
                phases[name]['reuse_hit_max_sample_share'] = {
                    key: max(values) / sum(values) if sum(values) else None
                    for key, values in parts.items()}
        if dispatches:
            spans = [end - start for thread, start, end in dispatches
                     if thread == samples[0]['thread'] and window_start <= start <= end <= window_end]
            phases[name]['same_thread_dispatch_samples'] = len(spans)
            phases[name]['estimated_same_thread_dispatch_cpu_ms_per_eop'] = (
                sum(spans) * 256 / len(pairs) / 1e6 if spans else None)
        phases[name].update(window_start_ns=window_start, window_end_ns=window_end,
                            eop_mean_interval_ms=(window_end-window_start) / len(pairs) / 1e6)
    return dict(session=str(session), runtime_sha256=launch["runtime_sha256"], events=rows,
                candidate=request['candidate'], pipeline_reuse=cycle['before'].get('pipeline_flat_reuse'),
                sample_count=len(samples), direct_draw_thread=samples[0]["thread"],
                release_ns=release, phases=phases, incomplete_boundary_samples=incomplete,
                performance_acceptance=False, protocol=protocol,
                budget_acceptance=False,
                limitation="Direct-draw CPU wall time is sampled once per 256-call block. "
                           "Per-EOP numbers are weighted estimates, not exact self time or "
                           "a rendered frame critical path. Protocol 1 buffer/texture clocks are "
                           "nested and must not be added to their parent phases. Protocol 2 "
                           "draw_prep_buffer_detail rows are a separate 1/1024 sample (a obtain, "
                           "b image invalidation, c hazard, d BindBuffers) and must not be added "
                           "to the nine phase estimates. "
                           "Same-thread direct dispatch estimates use separate one-in-256 samples. "
                           "Indirect draws and unsampled outliers remain outside this budget. "
                           "A draw_prep_dispatch row with nonzero c or d packs four "
                           "u32 spans: pipeline, bind, record, retire. They are not draw phases. "
                           "Protocol 1 enables nested clocks and is too intrusive for "
                           "budget acceptance. Protocol 2 times one phase per selected call, plus "
                           "an independent whole-draw control once per nine sampling blocks. "
                           "Phase estimates are from different calls: compare their sum with the control, "
                           "do not assume equality. Clock/trace overhead and sampling variation remain. "
                           "This diagnostic is never a lightweight FPS acceptance trial.")


def dispatch_prep_summary(session: Path):
    """Whole DispatchDirect CPU time, one call in 256. Not part of the direct-draw phases.

    When c or d is nonzero, c packs pipeline then bind and d packs record then retire,
    each as a u32 nanosecond span. a and b remain the whole call. Older traces leave
    both at zero and have no phase split.
    """
    total_ns = 0
    samples = 0
    phases = [0, 0, 0, 0]
    phased = 0
    with (Path(session) / "path-trace.csv").open(encoding="utf-8-sig", newline="") as stream:
        for raw in csv.DictReader(stream):
            if raw["event"] != "draw_prep_dispatch":
                continue
            samples += 1
            total_ns += int(raw["b"]) - int(raw["a"])
            packed_c = int(raw["c"])
            packed_d = int(raw["d"])
            if packed_c or packed_d:
                phased += 1
                phases[0] += (packed_c >> 32) & 0xffffffff
                phases[1] += packed_c & 0xffffffff
                phases[2] += (packed_d >> 32) & 0xffffffff
                phases[3] += packed_d & 0xffffffff
    summary = dict(samples=samples, total_ns=total_ns,
                   mean_us=total_ns / samples / 1e3 if samples else None)
    if phased:
        summary.update(phased_samples=phased, before_bind_ns=phases[0], bind_ns=phases[1],
                       record_ns=phases[2], retire_ns=phases[3])
    return summary


def buffer_detail_summary(session: Path):
    """Read draw_prep_buffer_detail rows. Not part of the nine-phase budget."""
    totals = {"obtain_ns": 0, "invalidate_ns": 0, "hazard_ns": 0, "bind_ns": 0}
    samples = 0
    with (Path(session) / "path-trace.csv").open(encoding="utf-8-sig", newline="") as stream:
        for raw in csv.DictReader(stream):
            if raw["event"] != "draw_prep_buffer_detail":
                continue
            samples += 1
            totals["obtain_ns"] += int(raw["a"])
            totals["invalidate_ns"] += int(raw["b"])
            totals["hazard_ns"] += int(raw["c"])
            totals["bind_ns"] += int(raw["d"])
    bind = totals["bind_ns"]
    shares = {key: (totals[key] / bind if bind else None)
              for key in ("obtain_ns", "invalidate_ns", "hazard_ns")}
    return dict(samples=samples, **totals, share_of_bind=shares,
                outside_bind_ns=bind - totals["obtain_ns"] - totals["invalidate_ns"] -
                totals["hazard_ns"] if bind else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = analyze(args.session)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    for name, phase in result["phases"].items():
        print(name, phase["samples"], phase["estimated_direct_draw_cpu_ms_per_eop"],
              phase["estimated_phase_cpu_ms_per_eop"])
