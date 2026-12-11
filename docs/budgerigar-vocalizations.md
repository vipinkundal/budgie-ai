# Budgerigar calls and English descriptions

Research notes for BudgieAI, 8 December 2026. Start with timestamped descriptions of the sounds and visible behavior in an Android recording. The literature reviewed here supports recognizing some call patterns and testing their social functions. It provides no validated mapping from natural budgerigar calls to English sentences.

## What frequency tells us

Frequency is how fast the sound wave repeats. A tone at 3 kHz vibrates 3,000 times per second. On a spectrogram, time runs left to right, frequency runs bottom to top, and color intensity shows how much energy is present. A chirp can leave a rising or falling trace. A sequence of calls leaves several marks whose spacing is measured separately from the frequencies within each call. A harmonic sound can leave several stacked traces, and the strongest trace can sit above the fundamental frequency. [Cornell Lab guide to reading spectrograms](https://www.allaboutbirds.org/news/how-to-use-spectrograms-learn-bird-songs/)

Measured contact calls from wild-caught and domesticated budgerigars concentrated much of their energy in **2–4 kHz**. Budgerigar listening experiments also found that this region matters for discrimination. Treat it as a useful measurement band. In Tu et al., contact calls and selected warble elements both concentrated energy there, and the acoustic features that helped distinguish them varied by bird. Follow the frequency contour through the sound, measure duration and bandwidth, and look at whether the sound stands alone or occurs inside a longer sequence. [Farabaugh, Dent & Dooling, 1998, study and DOI](https://doi.org/10.1037/0735-7036.112.1.74) · [Accessible author copy](https://www.academia.edu/118548929/Hearing_and_vocalizations_of_wild_caught_Australian_budgerigars_Melopsittacus_undulatus_) · [Park & Dooling, 1986](https://pubmed.ncbi.nlm.nih.gov/3732497/) · [Tu, Osmanski & Dooling, 2011, Fig. 1 and Table I](https://pmc.ncbi.nlm.nih.gov/articles/PMC3087398/)

## Reference points for the project

| Pattern | What the studies found | What BudgieAI can test |
| --- | --- | --- |
| Contact call | Adults can learn or share call forms with new flockmates, and developing birds can acquire multiple forms. [Farabaugh, Linzenbold & Dooling, 1994](https://pubmed.ncbi.nlm.nih.gov/8174348/) · [Brittan-Powell, Dooling & Farabaugh, 1997](https://pubmed.ncbi.nlm.nih.gov/9286093/) · [Moussaoui et al., 2023](https://pubmed.ncbi.nlm.nih.gov/37312548/) | Start with isolated short chirps. Test whether a recurring shape is associated with another bird calling or moving out of view, and whether a reply follows more often than in comparable windows. Check how the pattern varies across birds and sessions. |
| Warble | Warble can be a long stream of varied sounds. Tu et al. compared standalone contact calls with a selected subset of short, contact-like elements from warbles in four adult males. Figure 1 shows examples, and Table I compares duration, contours and energy. The study covers that subset under lab conditions. [Tu, Osmanski & Dooling, 2011](https://pmc.ncbi.nlm.nih.gov/articles/PMC3087398/) · [Tu's warble dissertation](https://drum.lib.umd.edu/items/2a6bf6c4-1764-4ff9-8e3e-aa77ef662158) | Label the whole bout as well as its short elements. Try `warble-like sequence` when a multi-note pattern is recognizable. Retain surrounding audio because a short excerpt can sound like an isolated chirp. |
| Alarm call | In a controlled playback study, receivers sometimes called or took flight, and responses varied with sex and season. Figure 1 shows one example used for playback. [Nicolas, Fraigneau & Aubin, 2004](https://www.scielo.br/j/aabc/a/b9YQbxbkMgD4XfkdzGBKZZx/?lang=en) | Use a descriptive label such as `rapid burst of calls` when audible. Record any naturally occurring disturbance and visible response independently. Reserve `possible alarm call` for a pattern with repeated supporting evidence. |
| Human-speech mimicry | Budgerigars can incorporate learned human speech sounds into warble. [Watanabe et al., 2025](https://pubmed.ncbi.nlm.nih.gov/40024383/) | If we later recognize clearly imitated words, display them as audible speech mimicry. Include nearby human speech and TV audio among examples used to check which source produced the sound. |

For listening alongside the paper figures, Michael Dahlem's field notes include in-flight contact calls and recordings labeled with observed situations. Yang and Long's 2025 work gives an example of segmenting warble and describing its acoustic structure, with accompanying materials on Zenodo. [Dahlem's budgerigar recordings](https://mdahlem.net/birds/12/budgy.php) · [Yang & Long, 2025](https://pmc.ncbi.nlm.nih.gov/articles/PMC12577536/) · [Zenodo materials](https://zenodo.org/records/14057061)

An October 2026 preprint by Zhao et al. reports recurring acoustic fragments in natural warble and in one bird's imitated English. Figure 2 zooms from a full minute of warble to individual elements and can help reviewers compare sounds across timescales. The paper studies how sounds are assembled. Evidence for a specific call function still comes from what birds do in context. [Zhao et al., 2026 preprint](https://pmc.ncbi.nlm.nih.gov/articles/PMC13738699/)

## How this fits the current code

- [`detect`](../src/budgie_ai/preprocessing/detect.py) proposes regions with changes in spectral energy across the available part of **1–10 kHz**. Keep this broader detector as the baseline and measure what a 2–4 kHz-only baseline would miss. Detector intervals can group several notes into one candidate, so review boundaries and retain longer context for warble.
- [`train`](../src/budgie_ai/preprocessing/train.py) already includes a **2–4 kHz** energy band. It summarizes frames over a two-second clip to learn call presence. Its percentiles discard frame order, so the current features cannot tell a rising contour from its time-reversed equivalent. For call-shape work, extract short time sequences from reviewed events. Start with duration, the strongest reliable frequency over time, bandwidth, changes in energy, and gaps between notes. Allow the frequency trace to be unknown for noisy or overlapping sounds.
- [`sample`](../src/budgie_ai/preprocessing/sample.py) already supplies detector candidates and random clips for audio review. Preserve original source timestamps and sample rates. Use the original Android video as the common timeline for audio and behavior annotations, keeping enough of the surrounding recording to distinguish isolated calls from bouts. Any analysis resampling should preserve this timeline and be checked for loss of useful high-frequency detail.

## First validation pilot

1. **Build a small reference set.** As a starting target, hand-review 30 clear events plus background or ambiguous examples from several ordinary sessions. Use the local WAV archive to practice detecting and labeling sound patterns. Use synchronized Android video for the context study. Include more than one bird or household when available. Collect normal activity with moments of quiet, household noise, human speech, and overlapping sounds.
2. **Record what can be observed.** Keep the session ID, pseudonymous bird ID if known, device, event start/end, surrounding bout interval if applicable, sound description, observable events before/during/after, and the visibility or source uncertainty. For example, `7.10–7.42 s | two short chirps | another bird called at 7.65 s | both sources visible` is an illustrative annotation. Use `unknown` if the source or context is unclear. Have a second reviewer independently label a subset and resolve disagreements before treating a label as reliable.
3. **Measure detection and call shape independently.** Hand-mark all events in selected continuous held-out clips so missed calls count. Report event precision and recall, boundary error, and false alarms per minute. On the same held-out sessions, compare 2–4 kHz energy alone with the broader detector, then compare band-only call-pattern labels with duration, contour, and bout context added. Report per-label precision and recall, common confusions, and how often the system abstains. Keep complete sessions together and use a held-out bird or household before making claims about recordings from new owners. A one-bird pilot can establish within-bird repeatability.
4. **Test one context association before adding a functional label.** For a candidate contact pattern, compare how often another bird replies in a predefined time window after the pattern with matched windows when other calls or no calls occur. Compare audio, visible context before the event, and both together. Score against independently labeled outcomes and keep the subsequent reply out of the inputs for that comparison. This tests whether the sound adds information beyond the visible situation. Repeat across sessions before exposing a tentative interpretation.

## English output examples

These examples illustrate how the Android results could read. Begin with the first row, and add more detail when the corresponding evidence is available.

| Evidence available | Example result |
| --- | --- |
| A clear audio event with a recognizable shape | **00:07 · Two short chirps.** |
| A clear event and a visible action | **00:07 · Two short chirps. The bird turned toward its cage mate.** |
| A verified recurring pattern with relevant context | **00:07 · Two short chirps. Possible contact call. The other bird replied.** |
| A candidate obscured by noise or an overlapping source | **00:07 · Possible bird sound. Background noise makes it unclear.** |

Begin with the existing detector and reviewed recording windows. The first decision is whether reviewers and the held-out audio agree on simple descriptions such as `short chirp` and `warble-like sequence`. That gives the app something concrete to say while we collect evidence for any interpretation of the call's function.

## First comparison of existing clips

On 11 December 2026, the [frequency comparison](../README.md#compare-frequency-patterns) scanned 1,096 two-second clips from nine source recordings. Of the 49 clips labeled `budgie` in the smaller review batches, 46 had a loud enough peak relative to their own background to enter the default comparison. The largest batch's default labels are available in the broader exploratory pool.

`clip-027` and `clip-037` from `review-batch-01` are the strongest cross-recording example the graph found starting from a reviewed reference peaking in 2–4 kHz. Both show a bright trace descending from around 3–3.5 kHz toward 2.5–3 kHz near the peak. `clip-035` also peaks near 3.3 kHz but holds a steadier band afterward. Compare these clips by listening alongside the spectrograms before assigning a sound label. The graph measures one prominent event per clip, so it can miss quieter calls and the structure of a longer bout.

### Recurring patterns in the sampled clips

Using `clip-027` and `clip-037` as seeds, the grouping pass found 45 similar downward sweeps across eight recordings. That includes the two seeds, three other clips labeled `budgie` in the review batches (`clip-029`, `clip-041`, and `clip-006`), and 40 clips carrying default labels or awaiting review. Recording 5 accounts for 22 of the 45 clips. The counts reflect the sampling mix and the strongest window in each clip.

| Pattern | All clips | Reviewed budgie clips |
| --- | ---: | ---: |
| Seed-like downward sweep | 45 | 5 |
| Steady band | 201 | 7 |
| Other falling contour | 79 | 6 |
| Rising contour | 73 | 6 |
| Variable contour | 166 | 6 |
| Outside band or unclear | 438 | 16 |
| Low contrast | 94 | 3 |
