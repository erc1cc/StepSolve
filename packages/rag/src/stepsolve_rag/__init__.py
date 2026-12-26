"""StepSolve's textbook corpus (phase 7).

Two openly licensed books, read from their source files at pinned commits:

- OpenStax *Calculus* Volumes 1-3 (CNXML with MathML), CC BY-NC-SA 4.0;
- Jim Hefferon, *Linear Algebra* (LaTeX), CC BY-SA 2.5 (or the GNU FDL).

``ingest`` splits them into passages (worked examples, rules, explanations), tags each
with the problem kinds and solver methods it is about, embeds them and loads them into
Postgres (pgvector). ``store.Corpus`` finds the passages closest to a problem, and the
passage to cite for each of the solver's own methods.
"""

from stepsolve_rag.passages import Passage

__all__ = ["Passage"]
