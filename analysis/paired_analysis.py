"""Paired mirror analysis for the dropped-30 rob-vs-E[Q] evals.

Pairs hands on (game_idx, hand_idx) across the two halves (a_team 0/1).
Each pair is the same deal, same forced bidder seat, same declaration —
one copy with rob's team bidding, one with E[Q]'s. The discordant pairs
(one side made the contract, the other didn't, holding identical cards)
are the pure play-skill signal; McNemar's test sizes it.
"""
import csv
import math
import os
import sys
from collections import defaultdict


def deal_context(key):
    path, game, hand = key
    return f"{os.path.join(path, 'per_hand.csv')}: game_idx={game}, hand_idx={hand}"


def forced_bidder(row, key):
    """Legacy files may omit either or both seat columns."""
    for field in ("bidder", "dealer"):
        if field in row and row[field] not in ("0", "1", "2", "3"):
            raise ValueError(f"{deal_context(key)}: invalid {field}={row[field]!r}")
    if "dealer" in row:
        expected = (int(row["dealer"]) + 1) % 4
        if "bidder" in row and int(row["bidder"]) != expected:
            raise ValueError(f"{deal_context(key)}: bidder={row['bidder']} must follow dealer={row['dealer']}")
        return expected
    if "bidder" in row:
        return int(row["bidder"])
    return None


def analyze(paths):
    """Load per_hand.csv from each directory in `paths` and compute paired stats."""
    pairs = {}  # (path, game, hand) -> {a_team: row}
    seen_files = {}
    for path in paths:
        filename = os.path.join(path, "per_hand.csv")
        with open(filename) as fh:
            stat = os.fstat(fh.fileno())
            identity = (stat.st_dev, stat.st_ino)
            if identity in seen_files:
                raise ValueError(f"duplicate input file: {seen_files[identity]} and {filename}")
            seen_files[identity] = filename
            for row in csv.DictReader(fh):
                key = (path, int(row["game_idx"]), int(row["hand_idx"]))
                for field in ("made", "bidder_is_a"):
                    value = row.get(field)
                    if value not in ("0", "1"):
                        raise ValueError(f"{deal_context(key)}: {field} must be 0 or 1, got {value!r}")
                team = row["a_team"]
                if team not in ("0", "1"):
                    raise ValueError(f"{deal_context(key)}: invalid a_team={team!r}")
                halves = pairs.setdefault(key, {})
                if team in halves:
                    raise ValueError(f"{deal_context(key)}: duplicate a_team={team}")
                halves[team] = row

    n_pairs = 0
    rob_made = eq_made = 0
    rob_only = eq_only = both = neither = 0
    a_marks = b_marks = hands = 0
    by_decl = defaultdict(lambda: [0, 0, 0])  # decl -> [rob_only, eq_only, pairs]

    for key, halves in sorted(pairs.items()):
        if len(halves) != 2:
            continue
        r0, r1 = halves["0"], halves["1"]
        for field in ("seed", "decl_id"):
            if any(not (row.get(field) or "").strip() for row in (r0, r1)):
                raise ValueError(f"{deal_context(key)}: missing {field}")
            if r0[field] != r1[field]:
                raise ValueError(f"{deal_context(key)}: mismatched {field}: {r0[field]!r} vs {r1[field]!r}")
        if {r0["bidder_is_a"], r1["bidder_is_a"]} != {"0", "1"}:
            raise ValueError(f"{deal_context(key)}: expected one bidder_is_a=1 and one bidder_is_a=0")
        bidder = forced_bidder(r0, key)
        other = forced_bidder(r1, key)
        if bidder != other:
            raise ValueError(f"{deal_context(key)}: mismatched bidder: {bidder} vs {other}")
        if bidder is not None:
            for row in (r0, r1):
                if (bidder % 2 == int(row["a_team"])) != (row["bidder_is_a"] == "1"):
                    raise ValueError(
                        f"{deal_context(key)}: bidder={bidder} inconsistent with "
                        f"a_team={row['a_team']}, bidder_is_a={row['bidder_is_a']}"
                    )
        # the copy where rob's team holds the bid: bidder_is_a == 1
        rob_copy = r0 if r0["bidder_is_a"] == "1" else r1
        eq_copy = r1 if rob_copy is r0 else r0
        n_pairs += 1
        rm, em = rob_copy["made"] == "1", eq_copy["made"] == "1"
        rob_made += rm
        eq_made += em
        d = by_decl[r0["decl_id"]]
        d[2] += 1
        if rm and not em:
            rob_only += 1
            d[0] += 1
        elif em and not rm:
            eq_only += 1
            d[1] += 1
        elif rm:
            both += 1
        else:
            neither += 1

    point_hands = margin = 0
    # unpaired-inclusive totals for the running tally cross-check
    for key, halves in pairs.items():
        for row in halves.values():
            hands += 1
            a, b = row.get("team_a_pts"), row.get("team_b_pts")
            if a and b:
                try:
                    a, b = int(a), int(b)
                except ValueError:
                    raise ValueError(f"{deal_context(key)}: invalid points A={a!r}, B={b!r}") from None
                # The arena records points after all seven tricks, even on a set.
                if a < 0 or b < 0 or a + b != 42:
                    raise ValueError(f"{deal_context(key)}: invalid points A={a}, B={b}, expected nonnegative scores totaling 42")
                bidder_points = a if row["bidder_is_a"] == "1" else b
                if (bidder_points >= 30) != (row["made"] == "1"):
                    raise ValueError(
                        f"{deal_context(key)}: bidder points={bidder_points} "
                        f"contradict made={row['made']} for bid 30"
                    )
                margin += a - b
                point_hands += 1
            won = (row["made"] == "1") == (row["bidder_is_a"] == "1")
            a_marks += won
            b_marks += not won

    n = rob_only + eq_only
    stats = {
        "instances": len(paths),
        "hands": hands,
        "point_hands": point_hands,
        "mean_margin": margin / hands if hands and point_hands == hands else None,
        "a_marks": a_marks,
        "b_marks": b_marks,
        "n_pairs": n_pairs,
        "rob_made": rob_made,
        "eq_made": eq_made,
        "both": both,
        "neither": neither,
        "discordant": n,
        "rob_only": rob_only,
        "eq_only": eq_only,
        "by_decl": {k: tuple(v) for k, v in by_decl.items()},
        "discordant_share": None,
        "discordant_ci": None,
        "mcnemar_z": None,
        "make_rate_diff": None,
        "make_rate_ci": None,
    }
    if n_pairs:
        diff = (rob_made - eq_made) / n_pairs
        stats["make_rate_diff"] = diff
    if n:
        p = rob_only / n
        # Wilson score interval for rob's share of discordant pairs.
        critical = 1.96
        denominator = n + critical**2
        center = (rob_only + critical**2 / 2) / denominator
        radius = critical * math.sqrt(rob_only * eq_only / n + critical**2 / 4) / denominator
        lower = 0.0 if rob_only == 0 else center - radius
        upper = 1.0 if eq_only == 0 else center + radius
        z = (rob_only - eq_only) / math.sqrt(n)
        sed = math.sqrt(n) / n_pairs  # paired: variance from discordants only
        stats["discordant_share"] = p
        stats["discordant_ci"] = (lower, upper)
        stats["mcnemar_z"] = z
        stats["make_rate_ci"] = (diff - 1.96 * sed, diff + 1.96 * sed)
    return stats


def format_report(stats):
    """Format the human-readable paired analysis report."""
    lines = [f"instances: {stats['instances']}"]
    hands = stats["hands"]
    if hands:
        lines.append(
            f"hands total {hands}: rob marks {stats['a_marks']} "
            f"({stats['a_marks']/hands:.1%}), eq {stats['b_marks']}"
        )
    else:
        lines.append("hands total 0: rob marks 0 (n/a), eq 0")

    n_pairs = stats["n_pairs"]
    mean = stats["mean_margin"]
    value = "n/a" if mean is None else f"{mean:+.3f}"
    lines.append(
        f"mean points per hand (rob - eq): {value} "
        f"(points on {stats['point_hands']}/{hands} hands, all hands include {hands - 2 * n_pairs} unpaired)"
    )
    lines.append(f"mirrored pairs: {n_pairs}")
    if n_pairs:
        lines.append(
            f"  rob made {stats['rob_made']} ({stats['rob_made']/n_pairs:.1%})   "
            f"eq made {stats['eq_made']} ({stats['eq_made']/n_pairs:.1%})  of the SAME deals"
        )
    else:
        lines.append("  rob made 0 (n/a)   eq made 0 (n/a)  of the SAME deals")

    n = stats["discordant"]
    lines.append(
        f"  both made {stats['both']}   neither {stats['neither']}   discordant {n}:"
    )
    lines.append(
        f"    rob-only {stats['rob_only']}   eq-only {stats['eq_only']}"
    )
    if n:
        p = stats["discordant_share"]
        lo, hi = stats["discordant_ci"]
        z = stats["mcnemar_z"]
        diff = stats["make_rate_diff"]
        dlo, dhi = stats["make_rate_ci"]
        lines.append(
            f"  discordant share rob {p:.1%}  95% Wilson [{lo:.1%}, {hi:.1%}]  (50% = even)"
        )
        lines.append(
            f"  McNemar z = {z:+.2f}  (|z|>1.96 = significant at 95%)"
        )
        lines.append(
            f"  make-rate edge rob-eq: {diff:+.2%} [{dlo:+.2%}, {dhi:+.2%}] per contract"
        )
    elif n_pairs:
        lines.append(f"  make-rate edge rob-eq: {stats['make_rate_diff']:+.2%} per contract")
    lines.append("\nby declaration (rob-only vs eq-only discordants / pairs):")
    for decl, (r, e, np_) in sorted(
        stats["by_decl"].items(), key=lambda kv: (-kv[1][2], kv[0])
    ):
        lines.append(f"  decl {decl}: rob {r:3d}  eq {e:3d}  pairs {np_}")
    return "\n".join(lines)


def main(argv=None):
    paths = sys.argv[1:] if argv is None else list(argv)
    stats = analyze(paths)
    print(format_report(stats))


if __name__ == "__main__":
    main()
