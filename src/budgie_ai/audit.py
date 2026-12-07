"""Inventory WAV files and measure audio quality without writing to the archive."""

import hashlib
import json
import math
import os
import stat
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

import numpy as np
import soundfile as sf

PROCESSING_VERSION = "audit-1"
HASH_BLOCK_BYTES = 1024 * 1024
WAV_SUFFIXES = {".wav", ".wave"}
BIT_DEPTHS = {"PCM_U8": 8, "PCM_S8": 8, "PCM_16": 16, "PCM_24": 24,
              "PCM_32": 32, "FLOAT": 32, "DOUBLE": 64}


@dataclass(frozen=True)
class AuditSettings:
    chunk_frames: int = 262144
    clipping_threshold: float = 0.999
    silence_dbfs: float = -60.0

    def __post_init__(self) -> None:
        if type(self.chunk_frames) is not int or self.chunk_frames <= 0:
            raise ValueError("chunk_frames must be a positive integer")
        for value in (self.clipping_threshold, self.silence_dbfs):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError("quality thresholds must be finite numbers")
        if not 0 < self.clipping_threshold <= 1:
            raise ValueError("clipping_threshold must be greater than 0 and at most 1")
        if not -300 <= self.silence_dbfs < 0:
            raise ValueError("silence_dbfs must be at least -300 and below 0")

    def signature(self) -> str:
        return json.dumps({**asdict(self), "libsndfile": sf.__libsndfile_version__}, sort_keys=True)


@dataclass
class Recording:
    source_path: str
    file_size_bytes: int | None = None
    mtime_ns: int | None = None
    ctime_ns: int | None = None
    device_id: str | None = None
    file_identity: str | None = None
    sha256: str | None = None
    container: str | None = None
    subtype: str | None = None
    codec: str | None = None
    bit_depth: int | None = None
    sample_rate: int | None = None
    channels: int | None = None
    frame_count: int | None = None
    duration_seconds: float | None = None
    peak_dbfs: float | None = None
    rms_dbfs: float | None = None
    clipping_ratio: float | None = None
    silence_ratio: float | None = None
    status: str = "ok"
    error: str | None = None

    def set_stat(self, info: os.stat_result) -> None:
        (self.file_size_bytes, self.mtime_ns, self.ctime_ns, self.device_id,
         self.file_identity) = file_signature(info)


def file_signature(info: os.stat_result) -> tuple[int, int, int, str, str]:
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, str(info.st_dev), str(info.st_ino)


def wav_paths(root: Path) -> Iterator[Path]:
    def raise_walk_error(error: OSError) -> None:
        raise error

    for folder, dirs, files in os.walk(root, onerror=raise_walk_error):
        directory = Path(folder)
        dirs[:] = sorted(name for name in dirs if not is_link(directory / name))
        for name in sorted(files):
            if Path(name).suffix.lower() in WAV_SUFFIXES:
                yield directory / name


def is_link(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == getattr(
        stat, "IO_REPARSE_TAG_MOUNT_POINT", -1
    )


class CorruptWav(ValueError):
    pass


class UnsupportedWav(ValueError):
    pass


def check_container(stream: BinaryIO, size: int) -> tuple[int, int, tuple[int, int] | None]:
    """Check chunk extents independently of decoders that tolerate truncated WAVs."""
    stream.seek(0)
    header = stream.read(12)
    if len(header) < 12:
        raise CorruptWav("Incomplete WAV header")
    signature = header[:4]
    if signature not in {b"RIFF", b"RIFX", b"RF64"} or header[8:] != b"WAVE":
        raise UnsupportedWav("Expected a RIFF, RIFX or RF64 WAVE container")
    endian = ">" if signature == b"RIFX" else "<"
    riff_size = struct.unpack_from(endian + "I", header, 4)[0]
    rf64_data_size = None
    if signature == b"RF64":
        ds64_header = stream.read(8)
        if len(ds64_header) != 8 or ds64_header[:4] != b"ds64":
            raise CorruptWav("RF64 requires a leading ds64 chunk")
        ds64_size = struct.unpack_from("<I", ds64_header, 4)[0]
        ds64 = stream.read(28)
        if ds64_size < 28 or len(ds64) != 28:
            raise CorruptWav("Incomplete RF64 ds64 chunk")
        riff_size, rf64_data_size, _, table_size = struct.unpack("<QQQI", ds64)
        if ds64_size < 28 + 12 * table_size:
            raise CorruptWav("Incomplete RF64 chunk size table")
        stream.seek(20 + ds64_size + (ds64_size & 1))

    riff_end = 8 + riff_size
    if not stream.tell() <= riff_end <= size:
        raise CorruptWav("Declared WAV container exceeds available bytes or has an invalid size")
    fmt = None
    data_size = None
    while stream.tell() < riff_end:
        chunk_header = stream.read(min(8, riff_end - stream.tell()))
        if len(chunk_header) != 8:
            raise CorruptWav("Incomplete WAV chunk header")
        chunk_id, chunk_size = struct.unpack(endian + "4sI", chunk_header)
        if signature == b"RF64" and chunk_size == 0xFFFFFFFF:
            if chunk_id != b"data":
                raise UnsupportedWav("RF64 uses a 64-bit size for a non-audio chunk")
            chunk_size = rf64_data_size
        chunk_end = stream.tell() + chunk_size
        if chunk_end > riff_end:
            raise CorruptWav(f"WAV chunk {chunk_id!r} exceeds the declared container")
        if chunk_id == b"fmt ":
            if fmt is not None or chunk_size < 16:
                raise CorruptWav("Missing or ambiguous WAV format information")
            fmt = stream.read(min(chunk_size, 40))
            if len(fmt) < 16:
                raise CorruptWav("Incomplete WAV format chunk")
        elif chunk_id == b"data":
            if data_size is not None or fmt is None:
                raise CorruptWav("Expected one WAV data chunk after the format chunk")
            data_size = chunk_size
        # Some writers omit the padding byte on the final odd-sized chunk.
        stream.seek(min(chunk_end + (chunk_size & 1), riff_end))

    if fmt is None or data_size is None:
        raise CorruptWav("WAV requires format and data chunks")
    tag, channels, rate, _, block_align, bits = struct.unpack_from(endian + "HHIIHH", fmt)
    if not channels or not rate or not block_align:
        raise CorruptWav("Invalid channel count, sample rate or block alignment")
    valid_bits = bits
    if tag == 0xFFFE:
        if len(fmt) < 40 or struct.unpack_from(endian + "H", fmt, 16)[0] < 22:
            raise CorruptWav("Incomplete extensible WAV format")
        valid_bits, _, tag = struct.unpack_from(endian + "HII", fmt, 18)
        valid_bits = valid_bits or bits
    if tag in {1, 3}:
        if not 0 < valid_bits <= bits or block_align != channels * ((bits + 7) // 8):
            raise CorruptWav("Invalid PCM or float WAV sample layout")
        if data_size % block_align:
            raise CorruptWav("WAV data ends in a partial audio frame")
        return channels, rate, (data_size // block_align, valid_bits)
    return channels, rate, None


def dbfs(amplitude: float) -> float | None:
    return 20 * math.log10(amplitude) if amplitude else None


def measure(audio: sf.SoundFile, settings: AuditSettings, result: Recording) -> None:
    peak = scaled_squares = 0.0
    frames = clipped = quiet = 0
    silence_threshold = 10 ** (settings.silence_dbfs / 20)
    for block in audio.blocks(blocksize=settings.chunk_frames, dtype="float64", always_2d=True):
        amplitudes = np.abs(block)
        block_peak = float(np.max(amplitudes))
        if not math.isfinite(block_peak):
            raise CorruptWav("WAV contains non-finite samples")
        if block_peak > peak:
            scaled_squares *= (peak / block_peak) ** 2
            peak = block_peak
        if peak:
            scaled_squares += float(np.square(amplitudes / peak).sum())
        frames += len(block)
        clipped += int(np.count_nonzero(amplitudes >= settings.clipping_threshold))
        quiet += int(np.count_nonzero(np.max(amplitudes, axis=1) <= silence_threshold))
    if frames != audio.frames:
        raise CorruptWav(f"Expected {audio.frames} frames but decoded {frames}")
    if frames:
        samples = frames * audio.channels
        result.peak_dbfs = dbfs(peak)
        if peak:
            result.rms_dbfs = dbfs(peak) + 10 * math.log10(scaled_squares / samples)
        result.clipping_ratio = clipped / samples
        result.silence_ratio = quiet / frames


def inspect_wav(path: Path, source_path: str, settings: AuditSettings) -> Recording:
    result = Recording(source_path)
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            raise UnsupportedWav("WAV path is not a regular file")
        result.set_stat(info)
        with path.open("rb") as stream:
            signature = file_signature(info)
            opened = os.fstat(stream.fileno())
            opened_signature = file_signature(opened)
            # Windows can expose different ctime values for a path and its open handle.
            if not os.path.samestat(info, opened) or opened_signature[:2] != signature[:2]:
                raise OSError("File changed before it could be read")
            hasher = hashlib.sha256()
            for block in iter(lambda: stream.read(HASH_BLOCK_BYTES), b""):
                hasher.update(block)
            result.sha256 = hasher.hexdigest()
            try:
                channels, rate, linear_pcm = check_container(stream, info.st_size)
                stream.seek(0)
                with sf.SoundFile(stream, mode="r") as audio:
                    result.container, result.subtype = audio.format, audio.subtype
                    result.codec = audio.subtype_info
                    result.channels, result.sample_rate = audio.channels, audio.samplerate
                    result.frame_count, result.duration_seconds = audio.frames, audio.frames / rate
                    result.bit_depth = linear_pcm[1] if linear_pcm else BIT_DEPTHS.get(audio.subtype)
                    if (audio.channels, audio.samplerate) != (channels, rate):
                        raise CorruptWav("Decoded rate or channel count disagrees with the WAV header")
                    if linear_pcm is not None and audio.frames != linear_pcm[0]:
                        raise CorruptWav("Decoded frame count disagrees with the WAV data size")
                    if not audio.frames:
                        raise CorruptWav("WAV contains no audio frames")
                    measure(audio, settings, result)
            finally:
                if (file_signature(os.fstat(stream.fileno())) != opened_signature
                        or file_signature(path.lstat()) != signature):
                    raise OSError("File changed during the audit")
    except UnsupportedWav as error:
        result.status, result.error = "unsupported", str(error)
    except CorruptWav as error:
        result.status, result.error = "corrupt", str(error)
    except sf.LibsndfileError as error:
        # libsndfile's public error enum assigns 2 to I/O errors and 4 to encodings it cannot decode.
        result.status = {2: "unreadable", 4: "unsupported"}.get(error.code, "corrupt")
        result.error = str(error)
    except OSError as error:
        result = Recording(source_path, status="unreadable", error=str(error))
    return result
