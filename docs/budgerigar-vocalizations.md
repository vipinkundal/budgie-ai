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

### Video review of the five reviewed sweeps

The five clips came from three source videos. Each reviewed WAV was matched back to the original MP4 audio at the clip location. The normalized audio correlations were 0.875–1.000 and the largest measured offset correction was 0.023 ms. The observations use about 1.5 seconds on either side of the acoustic peak, with more frames sampled close to the peak. Audio alignment locates the event in the video timeline. It leaves the emitting bird and the provenance of any edited soundtrack uncertain.

| Clip and source peak | Before | During | After |
| --- | --- | --- | --- |
| `clip-027` · 19:32.369 · *Happy Budgies 1* | Wide view of an aviary with nest boxes and distant birds. | The framing shifts slightly. Individual actions and beaks are too small to track. | The view remains wide. No clear response can be assigned to a bird. |
| `clip-037` · 00:30.870 · `videoplayback (1)` | Several birds are visible on the aviary mesh or branches. | Several remain perched or clinging to the mesh. The shot is wide and backlit. | A bird flies across the upper part of the shot. The video cuts to a different view about 0.8 seconds after the peak. |
| `clip-029` · 11:46.507 · *Happy Budgies 1* | Two budgies are on a diagonal perch. The lower, paler bird lifts its head. | Both stay on the perch with no clear movement tied to the peak. | Both stay on the perch. The pale bird makes a small head turn. |
| `clip-041` · 04:14.803 · `videoplayback (1)` | A blue budgie at the lower nest-box opening turns its head toward the hole. | It stays on the bracket with its head facing the opening and its beak hidden. | It remains there briefly, then turns outward. Another bird flutters into the area about 1.5 seconds after the peak. |
| `clip-006` · 1:03:35.306 · *Mango and Chutney* | A yellow and a turquoise budgie share a cage perch. The turquoise bird turns its head back toward the yellow bird. | Both stay on the perch. The turquoise bird is angled toward its neighbor. | The turquoise bird turns to face more forward. Both remain perched. |

Perching through the sweep is visible in all three closer views and among some birds in `clip-037`. The three closer views also show small head movements before the peak, in different directions and toward different targets. No specific action or response coincides consistently with the sweep, and the caller could not be identified confidently in any of the five examples. These clips give examples of context. Testing whether perching or head movement predicts this sound would require comparable windows from the same scenes without the sweep. Local evidence is in `data/analysis/downward-sweep-video-review`, with a timestamped frame sheet for each clip and the audio-alignment results.

### Matched moments without a detected sweep

I compared the five sweep windows with eight nearby windows from the same shots, using 0.75 seconds on each side of each midpoint. I used the nearest one or two nonoverlapping windows that passed the audio screen and kept a comparable view. The screen compared short spectra throughout each window with both seed sweeps. It flagged a matching downward trace with a similarity of 0.60 or higher, a drop of at least 0.25 kHz, and a local energy peak. Weak or masked sweeps could escape detection. I counted perching when at least one visible bird was perched or holding onto the mesh at the midpoint, and head movement when a visible bird clearly tilted, lifted, or turned its head within the window.

| Matched scene | Comparison midpoints in the source video | What was visible in the comparison windows |
| --- | --- | --- |
| `clip-006` · cage perch | 1:03:36.950, 1:03:30.950 | Both budgies perched at both midpoints. The turquoise bird turned its head in both windows. |
| `clip-027` · wide nest-box view | 19:28.050, 19:37.950 | The birds were too distant to score perching or head movement reliably in either group. |
| `clip-029` · diagonal perch | 11:50.000, 11:51.900 | Both budgies perched at both midpoints. The paler bird turned its head in both windows. |
| `clip-037` · backlit aviary | 00:23.450 | Birds held onto the mesh or perched on branches. The view was too wide and backlit to score head movement in either window. |
| `clip-041` · nest-box wall | 04:13.200 | A blue budgie perched on the upper bracket at the midpoint, turned its head, and then left the bracket. The sweep window shows a blue budgie on a lower bracket. |

Perching was present in 4 of 4 scorable sweep windows and 6 of 6 scorable comparison windows. Head movement was present in 3 of 3 scorable sweep windows and 5 of 5 scorable comparison windows. The same behaviors were common in both sets of windows. This is a small within-shot comparison, so it leaves open differences in the direction or timing of a particular movement. The local frame and spectrogram comparisons are in `data/analysis/downward-sweep-video-review/controls`.

### Video check of three additional patterns

Each new cluster uses two clips labeled `budgie` during audio review, from different recordings. Membership requires the same contour direction and at least 0.62 similarity to both references over −40 to +85 ms around the peak. This also applies to the steady cluster, which requires a narrow contour rather than a direction. The counts split clips out of the earlier steady, rising, and falling groups. For each cluster, I inspected the two reference video moments and two matches from additional recordings, using audio alignment and frames over ±0.75 seconds. The counts describe acoustic matches in the clip collection.

| Acoustic cluster | Clips / recordings | References | Matches from other recordings and visible actions |
| --- | ---: | --- | --- |
| Steady near 3.3 kHz | 55 / 9 | `clip-015`, `clip-035` | `clip-030` (26:22.304) shows several budgies on the ground. `clip-0272` (27:30.471) shows a green budgie holding its position with little movement. The reference clips show perched birds, and the blue bird in `clip-035` shifts along its perch after the peak. |
| Short upward sweep | 14 / 4 | `clip-025`, `clip-049` | `clip-0127` (38:26.987) shows a yellow budgie remaining perched with little movement near the peak. `clip-0830` (46:26.710) shows a flock on branches and no clear caller. The pale budgie in `clip-049` turns and raises its head. `clip-025` shows birds identified by the video's caption as Australian king parrots, so the speaker and the species of the sound remain unverified. |
| Higher downward sweep | 18 / 5 | `clip-036`, `clip-059` | In `clip-062` (58:32.118), the nearer yellow bird already has its head down as the sweep occurs. In `clip-0325` (1:03:10.618), a green budgie leans down along the hanging ladder after the peak. The blue bird in `clip-036` stays on its perch and `clip-059` shows several perched birds. |

The two pink-perch clips from the same video give a direct comparison of different shapes in a similar setting. The steady shape (`clip-035`) and the higher falling shape (`clip-036`) both occur while the visible blue budgie is perched. Across the 12 windows, the same sound shape appeared in different visible situations. Caller attribution remained uncertain, and the checks did not establish a specific repeated movement timed to any of the three patterns. Video frames and exact alignment metadata are in `data/analysis/additional-pattern-video-review`.

### Audit of the downward-sweep group

After the two individual clip removals, 44 clips remained in the downward-sweep group. I inspected a spectrogram of each full clip and a higher-resolution view around the peak. I kept candidates with a visible connected downward trace similar to the two references. Some apparent drops came from the strongest energy switching between separate notes. Other clips had overlapping traces that made the shape uncertain.

| Decision | Clips |
| --- | ---: |
| Retained in the downward-sweep group | 25 |
| Moved out because the sound shape differed | 12 |
| Moved out because the sweep was unclear | 7 |
| Empty clips found | 0 |

Every clip had a measurable audio signal. Quiet matches such as `clip-0869` stayed in the group when the descending trace was visible. The 25 matches come from three source recordings, with 18 from one recording. Two pairs from that recording, `clip-027` with `clip-0668` and `clip-029` with `clip-0578`, also have closely matching waveforms near the peak. The count is a count of clips. The [clip-by-clip decisions](../configs/downward-sweep-review.csv) are applied when the graph is rebuilt. Local review sheets are in `data/analysis/downward-sweep-audit`.

### Audit of the unclear group

I scanned the full two-second waveform of all 440 clips in the unclear group. The scan used overlapping spectrogram windows to look for matches to existing contour groups and flagged 95 clips for closer comparison. I checked the suggested moments and the full-clip spectrograms, and retained 26 matches with clear contours. The graph now opens each of those clips at the matched sound. Some clips contain a louder, unrelated sound elsewhere in the recording window.

| Destination | Clips moved from unclear |
| --- | ---: |
| Steady near 3.3 kHz | 10 |
| Seed-like downward sweep | 5 |
| Variable contour | 4 |
| Higher downward sweep | 3 |
| Short upward sweep | 3 |
| Other falling contours | 1 |

Eight clips were archived. Four already carried an empty label (`clip-032`, `clip-056`, `clip-0300`, `clip-0390`). Four were effectively silent at recorded level (`clip-0287`, `clip-0704`, `clip-0718`, `clip-0732`), with all samples below −60 dBFS and clip RMS below −80 dBFS. The unclear group now contains 406 clips, including weak or overlapping sounds whose shapes remain uncertain. The [reviewed placements](../configs/unclear-pattern-review.csv) record the selected clip times and reasons. The full scan and local review sheets are in `data/analysis/unclear-audit`.

### What the graph compares

The graph compares a roughly 0.3-second excerpt from each clip. Its full-clip spectrogram marks the excerpt on the original timeline. The zoom shows how energy changes in that excerpt. The full clip can contain other sounds. Color shows relative energy within each view, and sound outside 1–8 kHz can still be heard in playback.

In `clip-043`, the highlight begins around 1.71 seconds and runs to the clip end at 2.00 seconds. The visible vertical shapes show two bursts with energy spread across several frequencies. The old label interpreted a change in the strongest band as a pitch rise. The graph now groups this clip under **Broadband or overlapping sound**. For automatic contour labels, the strongest band and its two neighbors must account for at least 30% of the plotted energy in both parts of the window used for the contour estimate. The cutoff is a screening rule. A narrow track still needs review if notes overlap or the apparent pitch jumps between separate notes.

### Audit of other rising contours

I reviewed higher-resolution spectrograms of all 46 clips in **Other rising contours** and searched their full two-second windows for an upward trace outside the original highlight. I retained a clip when a connected ridge visibly climbed in frequency. A clear rising section could occur within a longer note that later leveled off or fell.

| Reviewed placement | Clips |
| --- | ---: |
| Other rising contours | 30 |
| Broadband or overlapping sound | 7 |
| Variable contour | 5 |
| Outside band or unclear | 3 |
| Other steady bands | 1 |

For example, `clip-1056` has a clear continuous rise into a flatter band. In `clip-0620`, a lower note climbs later in the clip beneath a louder steady tone, so the graph now highlights that later note. In `clip-045`, the strongest band switches between overlapping notes, so it now appears with broadband or overlapping sounds. The [clip-by-clip review](../configs/rising-contour-review.csv) records the selected times, destinations, and reasons. Local review sheets are in `data/analysis/rising-contour-audit`.

On a second pass, I reviewed the current highlights and full clips for all 30 retained clips. I kept 27 and moved `clip-0868` to **Outside band or unclear**, `clip-0948` to **Broadband or overlapping sound**, and `clip-1004` to **Variable contour**. I moved the highlights for `clip-0752` and `clip-0885` onto clearer rising strokes. The [review records](../configs/rising-contour-review.csv) reflect the second pass. Its local spectrograms are in `data/analysis/rising-contour-audit/second-pass`.

### Audit of other falling contours

I reviewed the highlighted sound and searched the full WAV for a clearer event in each of the 43 clips. I kept 30 clips with a continuous downward trace and shifted 16 of those highlights to show the falling stroke more clearly. I moved six clips to **Broadband or overlapping sound**, three to **Variable contour**, two to **Other rising contours**, and two to **Other steady bands**.

In `clip-0590`, a narrow ridge falls from about 3.34 to 2.69 kHz earlier in the clip. In `clip-0605`, the upper ridge stays near 3.8 kHz as a separate lower band changes in strength. The [clip-by-clip review](../configs/falling-contour-review.csv) records each destination, highlight time, and reason. Local spectrograms are in `data/analysis/other-falling-contour-audit`.

### Follow-up audit of outside-band or unclear clips

I screened all 410 clips in this group using a wider frequency range (about 1.05–7.9 kHz) and checked each proposed highlight or, where the scan found no narrow trace, the full-clip spectrogram. I moved 125 clips with visible shapes into the existing groups. The other 285 remain **Outside band or unclear**. No clip met the earlier effective-silence threshold.

| Destination | Clips moved |
| --- | ---: |
| Other steady bands | 61 |
| Other rising contours | 33 |
| Other falling contours | 23 |
| Broadband or overlapping sound | 7 |
| Variable contour | 1 |

For example, `clip-0400` has a steady ridge near 6.74 kHz above the automatic contour band, while a connected ridge in `clip-0244` falls from about 3.51 to 2.73 kHz. The broad shape assignments describe the highlighted sound and do not identify a caller. The [follow-up decisions](../configs/unclear-pattern-follow-up.csv) record the new group, time, and reason for each move. The scan and review sheets are in `data/analysis/unclear-audit/second-pass`.
