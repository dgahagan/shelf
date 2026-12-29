"""Pick one consecutive slice of a suite, for CI's parallel jobs.

A slice is a run of whole files in collection order. In the E2E suite the files
inside it still share one server and see each other's rows, as in the full serial
run. Only the rows of files in other slices are missing.
"""


def parse_shard(value: str) -> tuple[int, int]:
    """`"2/3"` -> `(2, 3)`. Anything else raises ValueError."""
    index, sep, total = value.partition("/")
    if not (sep and index.isdecimal() and total.isdecimal()):
        raise ValueError(f"expected I/N, for example 2/3; got {value!r}")
    if not 1 <= int(index) <= int(total):
        raise ValueError(f"I must be from 1 to N; got {value!r}")
    return int(index), int(total)


def in_shard(files: list[str], index: int, total: int) -> list[bool]:
    """For each test, given its file in collection order: is it in slice `index`?

    A file goes to the slice that holds its middle test, so every file is in
    exactly one slice and a new file needs no list to be added to.
    """
    first: dict[str, int] = {}
    count: dict[str, int] = {}
    for position, name in enumerate(files):
        first.setdefault(name, position)
        count[name] = count.get(name, 0) + 1
    # Integer arithmetic: (first + count / 2) * total / len(files).
    slice_of = {
        name: (2 * first[name] + count[name]) * total // (2 * len(files)) + 1 for name in first
    }
    return [slice_of[name] == index for name in files]
