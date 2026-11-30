"""
Safety limits that protect against runaway memory/disk/time usage.

Audio is decoded fully into memory (PCM), so a small compressed file or a typo
(e.g. ``iterations=100000``) can exhaust RAM or disk. Override at runtime if you
really need more::

    import audioprocess.limits as limits
    limits.MAX_OUTPUT_SECONDS = 2 * 3600
"""

#: Largest input file accepted (bytes).
MAX_INPUT_BYTES = 500 * 1024 * 1024

#: Longest audio a single operation may produce (seconds).
MAX_OUTPUT_SECONDS = 3600

#: Longest file ``concat`` may produce (seconds): 2 hours. Joined audio is held in memory
#: (about 635 MB per hour of 44.1 kHz stereo, roughly double while it is being joined).
MAX_CONCAT_SECONDS = 2 * 3600

#: Longest input that will be decoded (seconds). Guards against "audio bombs": tiny
#: compressed files that expand to gigabytes of PCM.
MAX_INPUT_SECONDS = 2 * 3600

#: Wall-clock limit for each FFmpeg/ffprobe call (seconds).
FFMPEG_TIMEOUT_SECONDS = 600
