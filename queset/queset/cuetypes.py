"""Cue types: the name and Serato color each kind of hotcue gets.

Colors are the 18 values Serato DJ Pro stores for hotcues (it shows them slightly brighter on screen).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class CueType:
    key: str
    name: str       # label written to the cue (shown on the pad / waveform in Serato)
    color: str      # hex RGB that Serato stores
    priority: int   # lower = kept first when there are more cues than pads


# Serato's stored hotcue palette, for the settings dropdown
SERATO_COLORS = {
    "Red": "CC0000",
    "Orange": "CC4400",
    "Amber": "CC8800",
    "Yellow": "CCCC00",
    "Lime": "88CC00",
    "Green (dark)": "44CC00",
    "Green": "00CC00",
    "Mint": "00CC44",
    "Seafoam": "00CC88",
    "Cyan": "00CCCC",
    "Light blue": "0088CC",
    "Blue": "0044CC",
    "Deep blue": "0000CC",
    "Indigo": "4400CC",
    "Purple": "8800CC",
    "Pink": "CC00CC",
    "Magenta": "CC0088",
    "Pink red": "CC0044",
}

DEFAULT_CUE_TYPES = {
    "intro": CueType("intro", "Intro", "00CC00", 0),
    "drop": CueType("drop", "Drop", "CC0000", 1),
    "build": CueType("build", "Build", "CC8800", 2),
    "predrop": CueType("predrop", "Pre-Drop", "CC4400", 3),    # 8 bars (32 beats) before each drop
    "breakdown": CueType("breakdown", "Breakdown", "0044CC", 3),
    "outro": CueType("outro", "Outro", "8800CC", 4),
    "groove": CueType("groove", "Groove", "CCCC00", 5),
    "phrase": CueType("phrase", "Bar", "00CCCC", 6),
}
