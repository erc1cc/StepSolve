from stepsolve_core.bench import run

# The design target is < 1 ms per typical problem; CI machines are noisy, so allow 5x.
LIMIT_S = 0.005


def test_typical_problems_parse_and_canonicalize_fast() -> None:
    medians = run(repeat=20)
    slow = {src: round(t * 1000, 3) for src, t in medians.items() if t > LIMIT_S}
    assert not slow, f"over {LIMIT_S * 1000} ms: {slow}"
