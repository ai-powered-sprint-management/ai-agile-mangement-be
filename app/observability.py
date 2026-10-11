from collections import Counter
from time import perf_counter


metrics = Counter()


def increment(name: str, value: int = 1) -> None:
    metrics[name] += value


def timed(name: str):
    start = perf_counter()

    def finish() -> None:
        increment(name)
        metrics[f"{name}_seconds_total"] += perf_counter() - start

    return finish


def snapshot() -> dict[str, float | int]:
    return dict(metrics)