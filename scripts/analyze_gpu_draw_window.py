"""Report sampled graphics timestamps for one submission in a bounded critical trace."""
import argparse
import csv
import json
from pathlib import Path


def analyze(session, tick):
    meta = json.loads((session / "path-trace.json").read_text(encoding="utf-8-sig"))
    if not meta["complete"] or any(meta[k] for k in ("dropped", "io_failed", "cutoff_publishers")):
        raise ValueError("Incomplete trace")
    bounds, identities = {}, {}
    indirect_args = {}
    submissions, workloads = [], []
    dispatch_positions = []
    count = 0
    with (session / "path-trace.csv").open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            count += 1
            kind = row["event"]
            if kind not in ("gpu_draw_bounds", "gpu_draw_identity", "gpu_session_bounds",
                            "gpu_session_workload", "gpu_dispatch_position", "gpu_indirect_arguments"):
                continue
            a, b, c, d = (int(row[k]) for k in "abcd")
            if kind.startswith("gpu_draw_"):
                table = bounds if kind == "gpu_draw_bounds" else identities
                ident = int(row["id"])
                if not ident or ident in table:
                    raise ValueError("Invalid or duplicate draw sample ID")
                table[ident] = a, b, c, d
            elif kind == "gpu_indirect_arguments":
                if a == tick:
                    if b in indirect_args:
                        raise ValueError("Duplicate indirect argument snapshot for draw")
                    indirect_args[b] = dict(vertex_count=c & 0xffffffff, instance_count=c >> 32,
                                            first_vertex=d & 0xffffffff, first_instance=d >> 32)
            elif kind == "gpu_dispatch_position":
                if a == tick:
                    dispatch_positions.append(dict(preceding_draws=b, shader=hex(c),
                                                   dispatch_number=d))
            elif a == tick and d == 0:
                (submissions if kind == "gpu_session_bounds" else workloads).append((b, c))
    if count != meta["events"] or len(submissions) != 1 or len(workloads) != 1:
        raise ValueError("Missing or ambiguous graphics submission or incomplete event stream")
    start, end = submissions[0]
    total, dispatches = workloads[0]
    samples = []
    for ident, (begin, finish, sample_tick, queue) in bounds.items():
        if (sample_tick, queue) != (tick, 0):
            continue
        if ident not in identities:
            raise ValueError(f"Missing identity for draw sample {ident}")
        shader, ordinal, declared_total, reserved = identities[ident]
        if not (start <= begin <= finish <= end and 0 <= ordinal < total and
                total == declared_total and reserved == 0):
            raise ValueError("Draw timestamp or ordinal outside submission")
        samples.append(dict(ordinal=ordinal, shader=hex(shader), begin_ms=(begin-start)/1e6,
                            end_ms=(finish-start)/1e6))
        if ordinal in indirect_args:
            samples[-1]["gpu_indirect_arguments"] = indirect_args.pop(ordinal)
    if indirect_args:
        raise ValueError("GPU indirect arguments lack matching draw timestamp")
    samples.sort(key=lambda sample: sample["ordinal"])
    if not samples or len({s["ordinal"] for s in samples}) != len(samples):
        raise ValueError("No draw samples or duplicate draw ordinal in selected tick")
    dispatch_positions.sort(key=lambda pos: pos["dispatch_number"])
    last_number, last_draws = 0, 0
    for pos in dispatch_positions:
        number, preceding = pos["dispatch_number"], pos["preceding_draws"]
        if not (last_number < number <= dispatches and last_draws <= preceding <= total):
            raise ValueError("Invalid dispatch order within submission")
        last_number, last_draws = number, preceding
    gaps = []
    for left, right in zip(samples, samples[1:]):
        gap = right["begin_ms"] - left["end_ms"]
        if gap < 0:
            raise ValueError("Overlapping draw timestamps within submission")
        gaps.append(dict(after_draw=left["ordinal"], before_draw=right["ordinal"], gap_ms=gap))
    largest = sorted(gaps, key=lambda row: row["gap_ms"], reverse=True)[:10]
    for row in largest:
        # Draw ordinals are zero-based; preceding_draws counts completed draw records.
        row["recorded_dispatches"] = [pos for pos in dispatch_positions
                                      if row["after_draw"] < pos["preceding_draws"] <= row["before_draw"]]
    return dict(tick=tick, draws=total, dispatches=dispatches, duration_ms=(end-start)/1e6,
                largest_inter_sample_gaps=largest,
                sample_count=len(samples), samples=samples, dispatch_positions=dispatch_positions)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("tick", type=int)
    args = parser.parse_args()
    print(json.dumps(analyze(args.session, args.tick), indent=2))
