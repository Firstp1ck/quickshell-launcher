"""Statistics of one measure and the comparison of two runs."""

import statistics

# A difference below this can be the state of the computer rather than the change under test,
# also when the values within each run lie close together.
SMALLEST_CHANGE = 0.10
FEWEST_VALUES = 5


def summary(what, unit, values):
    """Describe the values of one measure; the percentiles are interpolated between values."""
    deciles = statistics.quantiles(values, n=10, method="inclusive") if len(values) > 1 else [values[0]] * 9
    numbers = {"median": statistics.median(values), "p10": deciles[0], "p90": deciles[-1],
               "min": min(values), "max": max(values)}
    return {"what": what, "unit": unit, "n": len(values),
            **{name: round(number, 4) for name, number in numbers.items()}}


def verdict(before, after):
    """Name the direction of a change that is larger than the spread, or say why there is none.

    All of these must hold: both runs have at least FEWEST_VALUES values, each median lies outside the
    range from p10 to p90 of the other run, and the medians differ by at least SMALLEST_CHANGE.
    """
    if min(before["n"], after["n"]) < FEWEST_VALUES:
        return "too few values"
    low, high = sorted((before, after), key=lambda each: each["median"])
    apart = low["median"] < high["p10"] and high["median"] > low["p90"]
    if not apart or high["median"] - low["median"] < SMALLEST_CHANGE * before["median"]:
        return ""
    return "lower" if after is low else "HIGHER"


def differences(before, after):
    """List what makes two reports less comparable, apart from the commit."""
    found = []
    for name in ("mode", "versions", "data"):
        if before[name] != after[name]:
            found.append(f"{name}: {before[name]} / {after[name]}")
    for title, one, other in (("only in the first", before, after), ("only in the second", after, before)):
        if missing := sorted(set(one["measures"]) - set(other["measures"])):
            found.append(f"{title}: {', '.join(missing)}")
    return found


def table(header, rows):
    """Align the first column to the left and the others to the right."""
    lines = [header, *rows]
    widths = [max(len(line[column]) for line in lines) for column in range(len(header))]
    return "\n".join("  ".join(cell.ljust(width) if column == 0 else cell.rjust(width)
                               for column, (cell, width) in enumerate(zip(line, widths))).rstrip()
                     for line in lines)


def number(value):
    return f"{value:.2f}"


def report_table(report):
    return table(["measure", "unit", "n", "median", "p10", "p90", "min", "max"],
                 [[name, each["unit"], str(each["n"]), *(number(each[key]) for key in
                                                         ("median", "p10", "p90", "min", "max"))]
                  for name, each in report["measures"].items()])


def comparison_table(before, after):
    rows = []
    for name, old in before["measures"].items():
        if new := after["measures"].get(name):
            change = f"{(new['median'] / old['median'] - 1) * 100:+.1f} %" if old["median"] else "-"
            rows.append([name, old["unit"], number(old["median"]), number(new["median"]), change, verdict(old, new)])
    return table(["measure", "unit", "before", "after", "change", "beyond spread"], rows)
