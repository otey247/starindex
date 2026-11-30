# Checks on generated text

Every Ask answer, research report and comparison narrative goes through three checks after generation.
None of them rewrites the text; each reports what it found, and the interface shows the findings next to
the sentence they concern.

| Check | What it establishes | How | Can be wrong? |
|---|---|---|---|
| Citations | every `[E#]` refers to retrieved evidence; every repository named is in the library | code | no |
| Facts | figures, comparisons, superlatives, licenses, dates and archived/maintained claims agree with the evidence and the repository metadata | code (`agent/factcheck.py`) | only by not recognising a claim |
| Claim support | the cited passage states what the sentence says | local entailment model (`agent/support.py`) | yes — measured below |

## Claim support

Model: `cross-encoder/nli-MiniLM2-L6-H768`, quantised ONNX file (83 MB), run on CPU through ONNX Runtime.
Downloaded on first use into the models folder; in offline mode without the file the check reports that
it did not run rather than passing.

Method: each prose sentence that carries a citation is the hypothesis, with citation marks and Markdown
removed. The cited passages are cut into premises — every sentence, every pair of neighbouring sentences
and larger blocks — and the twelve sharing most words with the sentence are judged. A sentence is
*unsupported* when no premise entails it (probability below 0.25) and *contradicted* when, in addition,
some premise contradicts it with probability 0.9 or more. A sentence of the form "X does A and does B"
that fails whole is accepted when both halves are entailed. Skipped: headings, tables, code, sentences
under five words, sentences that only cite metadata (the fact check verifies those exactly) and
sentences that say the evidence does not cover something.

### Measured

`python eval/support_eval.py` on `eval/support_set.json`: 92 sentence/passage pairs over ten README-style
passages, hand-labelled as supported (45), unsupported (26) or contradicted (21). Ten are compound
sentences. Run on the 4-core build VM on 2026-11-30.

| Measure | Result |
|---|---|
| Supported sentences accepted | 45 of 45 |
| Unsupported sentences flagged | 25 of 26 |
| Contradicted sentences flagged | 20 of 21 |
| Contradicted sentences given the "contradicted" verdict (rather than "unsupported") | 16 of 21 |
| Time | 23 s for 92 sentences (about 0.25 s per sentence) |

The two misses: "Ollama provides an OpenAI-compatible endpoint" was accepted against a passage that only
mentions a REST API, and "Celery 5.5 requires Python 3.11 or newer" was accepted against a passage that
says 3.8 or newer — the model is weak on version arithmetic, which the fact check does not cover either.

How much weight these numbers bear:

- **Not a held-out measurement.** The windowing method, the model and the thresholds were chosen on this
  same set. The first configuration tried (larger model file, 700-character premises) wrongly flagged 12
  of 39 supported sentences; that is the kind of error to expect when text differs from the set.
- **The passages and labels were written by the build agent**, in the style of real READMEs, not sampled
  from model output on your library. Real answers paraphrase more freely.
- Results vary slightly between runs with the quantised file (batch composition changes rounding); a
  borderline sentence can change verdict.

For these reasons a claim-support finding is a prompt to click the citation, not a verdict. It is shown
separately from the fact check, and `starindex verify` reports flagged statements as a manual step, not
a failure.

## Corrected regeneration

When the fact check or the claim-support check finds problems, *Regenerate with corrections* produces one
new version: same evidence, the authoritative facts block, the previous text and the list of problems
with the correct values. The new version is a separate report linked to the original, checked again, and
shown beside it. It is offered once per answer; a corrected version that still has problems says so.

Verified with the scripted test model that states a wrong star count (`fake-wrongfacts`): the original is
flagged, the regeneration passes, the original text is kept. Not yet run against a live model.
