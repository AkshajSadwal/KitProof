"""Public job material. The verifier's reference catalog lives in verify.py."""

FIXTURE_ID = "school-kits"
BRIEF = "Give each of four pupils one notebook and one pen for at most 45 rupees."
DEMAND = {"pupils": 4, "books_per_pupil": 1, "pens_per_pupil": 1, "cap": 4500}
QUOTES = """Pack A: 4 notebooks and no pens; Rs 30.
Pack B: pens x4 (no notebooks). Price Rs 10.00.
Pack C: 2 pens plus 2 notebooks, INR 19.
Pack D: a pair of notebooks and a pair of pens, Rs 20.
Pack E: 4 notebooks with 4 pens, Rs 39.01.
There is one of each pack."""


def job_input():
    return {"brief": BRIEF, "demand": DEMAND.copy(), "quotes": QUOTES}
