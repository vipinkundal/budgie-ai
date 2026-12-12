# BudgieAI

BudgieAI is a bioacoustics project for exploring recurring patterns in budgerigar recordings. The Android app records and plays back video with sound and can send clips to a configured BudgieAI contribution server. Timestamped results alongside playback are planned, starting with English.

The Python tools run on the BudgieAI machine. Reviewers select intervals from contributed videos, record visible behavior, and label the trimmed audio for training.

## Android app

Open `android/` in Android Studio with JDK 17 or newer and Android SDK 36 installed. Run the `app` configuration on an Android 8.0 or newer device with a rear camera and microphone. Use the Gradle wrapper to build the debug APK from PowerShell.

```powershell
cd android
.\gradlew.bat :app:assembleDebug :app:lintDebug
```

Allow camera and microphone access, then record a short video and stop it to review playback. Recordings stop automatically at 60 seconds. The app saves the current clip privately on the device and reopens it on launch. Use **Discard and retake** to delete it and capture another clip. Test the video and microphone with a physical phone.

## Collect training recordings

Users can record and play clips locally. To contribute, they sign in, confirm their email, and agree to share the clip for training. Confirmation and reset links expire after 30 minutes. The confirmation page also asks for the account password so a mailbox owner cannot accidentally activate a password chosen by someone else.

Use `deploy/compose.yaml` for a dedicated `budgie-ai` Docker project with an HTTPS proxy, a private API, and a named volume. Set `BUDGIE_PUBLIC_ORIGIN` to the public HTTPS origin, including the port if it differs from 443. Set `BUDGIE_TLS_DIR` to the directory containing `fullchain.pem` and `privkey.pem`. Set `BUDGIE_HTTPS_PORT` to the available public port, which defaults to 8443. Set `BUDGIE_SMTP_HOST`, `BUDGIE_SMTP_FROM`, `BUDGIE_SMTP_USER`, and `BUDGIE_SMTP_PASSWORD` for an authenticated sender over SMTP with implicit TLS. The SMTP port defaults to 465 and can be set with `BUDGIE_SMTP_PORT`. Keep the SMTP credentials out of the repository.

Build and sign the Android APK with `budgieContributionOrigin` set to the same public origin. Put the signed file at `budgie-ai.apk` inside `BUDGIE_APK_DIR`, then launch the Docker project from the repository root. Distribute the APK from `/download/budgie-ai.apk`. The link is public and rate-limited so a user can install the app before creating an account. SQLite records accounts, when an APK transfer started and when the server finished writing it, and approved uploads. An APK transfer is independent of whether the user installs it.

```powershell
docker compose -f deploy/compose.yaml up -d --build
```

The upload proxy verifies the account before forwarding the video body. The API also checks the account, consent, file size and media tracks. Pending clips stay in a private, bounded, memory-backed queue until a reviewer watches and listens to them. They expire after 24 hours or when the upload container stops. Use the commands below to view the queue and read out a pending video by ID. Keep reviewer copies private and delete a rejected copy when finished.

```powershell
docker compose -f deploy/compose.yaml exec upload ls /quarantine
docker compose -f deploy/compose.yaml cp upload:/quarantine/<id>/original.mp4 .\review.mp4
docker compose -f deploy/compose.yaml exec upload budgie-ai decide-contribution --inbox /inbox --pending /quarantine --id <id> approve
```

Approve only when a bird is clearly visible or audible. Use `reject` for unrelated or ambiguous media. Rejection removes the pending clip. Approval copies the original and its consent receipt to the permanent inbox and creates the upload's SQLite record. Users can check the result from the clip review screen.

## Trim and review contributions

Play the original MP4 and note when the sound and visible behavior occur. In a CSV, select intervals up to two seconds long. Include examples of calls and background sounds. Use one row per interval and leave the behavior field blank when the video does not show what happened.

```csv
contribution_id,start_seconds,end_seconds,observed_behavior
8f37602d-f11a-4213-a8b2-c1e6ad1575e3,6.1,8.1,Turned toward another bird
8f37602d-f11a-4213-a8b2-c1e6ad1575e3,10,12,
```

```powershell
.\.venv\Scripts\budgie-ai.exe review-contributions --selections .\data\selections.csv --output .\data\processed\contributions-01
```

The command writes WAV clips, the original contribution ID in each manifest entry's source filename, frame ranges on the video timeline, and your behavior notes. Play each WAV and fill in `review.txt` before running [the CUDA trainer](#train-a-clip-classifier). It learns whether a clip contains an audible budgie call. To see the resulting English descriptions on a new audio recording, use [the local listener](#listen-for-possible-calls).

## Planned video analysis flow

1. The Android app captures video and microphone audio in one clip. The original clip provides the common timeline for playback and analysis.
2. The server analyzes the video for visible movements and behavior, such as hopping between perches or turning toward another bird. It records when each observation occurs and allows for gaps when the bird is off-screen or obscured.
3. The server extracts the audio, preserving its timing relative to the video. It detects vocalizations and describes their sound patterns. Behavior before, during, and after a call can help interpret its possible purpose when supported by labeled examples.
4. The app displays what the bird did, what sound it made, and any tentative interpretation together. For example, an entry could read **00:07 · Turned toward another bird · Two short chirps · Possible contact call**. If the sound is clear but its purpose is uncertain, the app can still report the sound and visible behavior. An optional playful caption should be labeled as an interpretation.

## Model development

BudgieAI trains its acoustic and behavior models from scratch on local hardware using its own recordings and labels. Model training requires the system's NVIDIA GPU. Training and inference run locally on the BudgieAI machine, without hosted model APIs, third-party model weights, or existing LLMs. The Android app sends recordings only to the BudgieAI server. English results use templates populated by the model's observations and supported interpretations.

The first training target is to detect budgie calls and find recurring sound patterns. Evaluations use recordings from sessions held out of training when session information is available.

The [budgerigar vocalization research notes](docs/budgerigar-vocalizations.md) cover frequency and call shape, published examples of call types, and a pilot for turning recorded sounds and visible behavior into timestamped English descriptions.

To study what a call might communicate, label vocalizations and visible behaviors on the same recording timeline. Compare how pitch changes over time, the length of the sound, and the rhythm of repeated calls. Existing audio-only recordings can support call detection and sound pattern classification. Learning associations between calls and behavior requires synchronized video or timestamped observations. Evaluate whether associations repeat in held-out birds and recording sessions before presenting them in the app.

## Dataset audit setup on Windows

Use Python 3.11 or 3.12. Run these commands from the project directory in PowerShell. Use `-3.11` in the first command if that is your installed version.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[test]'
.\.venv\Scripts\python.exe -m pytest
```

## Run an audit

Point `--input` at an original WAV file or the folder that holds the recordings. If you keep a local archive inside this project, use `data\raw`, which is ignored by Git along with all generated data. The scanner opens each source file in binary read mode and keeps audit output outside the archive or the selected file's parent folder. Directory scans walk subdirectories and recognize `.wav` and `.wave` in any letter case. Linked directories are skipped, and linked WAV files are recorded as unsupported.

```powershell
.\.venv\Scripts\budgie-ai.exe audit --input 'D:\Recordings\Budgies' --config .\configs\audit.toml
```

The default output is `data\manifests\audit.sqlite`. Use `--manifest` to choose another database outside the archive. `--quiet` prints just the totals and manifest path. Per-file issues are recorded in SQLite and counted in the summary. An audit that finishes its inventory exits with `0` even if some files have issues. Operational errors exit with `1`, and an interrupted audit exits with `130`.

Rerun the same command to resume. Each file is committed separately. Successful rows are reused when file size, timestamps, file identity, scanner version, decoder version, and settings match. Issue rows are retried. Use `--force` to read and hash every file again, including any whose content may have changed with its metadata preserved. After a complete directory walk, paths that disappeared from that input root are removed from the manifest. A single-file audit updates only the selected file's row. Each manifest supports one active audit at a time.

## Read the manifest

Open the database locally in a SQLite browser or use Python's `sqlite3` module. Query the `recordings` view for metadata and duplicate flags. `source_path` is relative to `input_root`, and `recording_id` is the SHA-256 of the complete file when hashing succeeds. Exact duplicates share an ID. Each copy has its own row, and `duplicate_of` points to the first matching path in SQLite sort order within the same input root. Identical audio in files with different headers or metadata may have different hashes.

```sql
SELECT source_path, container, subtype, sample_rate, channels, bit_depth,
       duration_seconds, status, error, duplicate_of
FROM recordings
ORDER BY input_root, source_path;
```

The audit checks WAV headers and chunk boundaries, verifies linear PCM and float frame counts against the data size, and decodes in bounded blocks. It records corrupt, unsupported, and unreadable files. Some codec-specific damage can escape detection if the decoder accepts it. The manifest stores the decoder's container and subtype, a codec description, and the sample metadata available for that format.

## Quality metrics

The audit measures decoded samples at the original sample rate using full-scale amplitude `1.0`. The thresholds in `configs/audit.toml` are starting points for inspecting the archive.

| Field | Definition |
| --- | --- |
| `peak_dbfs` | `20 × log10(peak absolute sample)` across all channels. |
| `rms_dbfs` | `20 × log10(root mean square)` across all samples and channels. |
| `clipping_ratio` | Fraction of samples at or above the configured absolute amplitude threshold, `0.999` by default. It flags near-full-scale samples for inspection. |
| `silence_ratio` | Fraction of sample frames where every channel is at or below the configured amplitude threshold, `−60 dBFS` by default. A frame contains one sample per channel at the same instant. |

Zero-amplitude peak and RMS appear as SQL `NULL` because their dBFS value is negative infinity. For a successful silent file, `silence_ratio` is `1.0`. Files with missing or non-finite audio samples are flagged as corrupt. Metrics are computed over the full recording regardless of block size, subject to floating-point rounding.

## Detect candidate events

Run the detector on a WAV that passed the audit. For example, after auditing the sample into `data\manifests\sample-audit.sqlite`:

```powershell
.\.venv\Scripts\budgie-ai.exe detect --input 'D:\Recordings\Budgies\sample.wav' --manifest .\data\manifests\sample-audit.sqlite --output .\data\annotations\sample-candidates.jsonl
```

The baseline compares spectral energy and positive spectral flux to local medians in five-second batches. It analyzes 20 ms windows every 5 ms in the available portion of 1–10 kHz and takes the strongest channel. It merges nearby detections up to a 100 ms gap, keeps candidate intervals from 30 ms to 5 s, and records 150 ms of review context when available. These are initial thresholds for development. The first JSONL row contains the source hash, detector settings, and sample rate. Subsequent rows contain pending candidates with half-open source frame offsets, timestamps, and context frame offsets.

## Sample clips for review

From the project directory, pass a batch index containing `audit_manifest` and `recordings`. Manifest paths and each recording's `candidate_file` path are relative to the project directory. Each recording also supplies its `recording_id`.

```powershell
.\.venv\Scripts\budgie-ai.exe sample --index .\data\annotations\sample-batch\index.json --output .\data\processed\review-batch-01
```

The command tries to sample one detector candidate per recording quarter and one randomly chosen window per half. It writes up to six two-second WAVs per recording, preserves the source timestamps and sample rates, and skips overlapping clips from a recording and exact duplicate PCM across the batch. Use `review.txt` to mark budgie calls, background sounds, mixed clips, or uncertain clips. Keep original recording sessions together when reserving audio for held-out evaluation.

## Train a clip classifier

With an NVIDIA GPU and CUDA 12.x Toolkit, install the training dependency into the project virtual environment. The `train` command requires CUDA for feature extraction, fitting, and evaluation. It stops if CUDA is unavailable and records the GPU in the model JSON.

```powershell
.\.venv\Scripts\python.exe -m pip install -e '.[train-cuda12]'
.\.venv\Scripts\budgie-ai.exe train --review .\data\processed\review-batch-01\review.txt --output .\data\models\budgie-call-pilot-v01.json
```

The pilot fits logistic regression to spectral features using `budgie` and `background` labels. Repeat `--review` to combine batches. The trainer checks for duplicate clip audio, holds out each source WAV in turn, and reports call sensitivity and background specificity. Clip timestamps are preserved as review notes. The training target is call presence anywhere in a two-second clip.

If a batch uses a default `budgie` label for clips that have only been spot-checked, pass its path with both `--review` and `--assumed-budgie-review`. Each assumed positive receives 5% of a reviewed clip's weight before class balancing. Scoring uses reviewed labels and holds out the entire source recording, including any assumed positives from that source. The report also gives a reviewed-only comparison on the same scoring labels. `empty`, `mixed`, and `unsure` clips are excluded. Timing notes have no effect on training.

## Listen for possible calls

```powershell
.\.venv\Scripts\budgie-ai.exe listen --input 'D:\Recordings\Budgies\sample.wav' --model .\data\models\budgie-call-pilot-reviewed-v03-cuda.json
```

The local pilot prints an English description for each window that passes the call threshold. Windows are up to two seconds long and the timestamps identify review intervals. Interpretation of call types or functions requires recordings with corresponding behavior labels and separate evaluation.

## Compare frequency patterns

With the four local review batches in `data/processed`, build the offline spectrogram comparison and open it in a browser.

```powershell
.\.venv\Scripts\python.exe .\scripts\compare_clip_patterns.py
Invoke-Item .\data\analysis\clip-patterns.html
```

Select a row in the frequency-count chart to browse the clips behind it. The counts use one sound window per clip. Switch **Count clips** to **Reviewed budgie clips** to see the clips carrying reviewed positive labels. The chart includes the original downward sweep and three narrower groups based on the shape of the spectrogram near the peak. The [video review](docs/budgerigar-vocalizations.md#video-check-of-three-additional-patterns) records which actions were visible in examples from different recordings.

Each card shows the full clip with the comparison window highlighted. Use **Play highlighted window** to hear the roughly 0.3-second excerpt the graph compares, or **Play full clip** to hear it in context. The graph centers the highlight on the reviewed sound when one is available and otherwise uses the strongest moment in 1–8 kHz. It shows up to three sufficiently similar windows from other recordings. Keep the report inside `data/analysis` so its local audio links work.
