"""Use the exact L45 prompt and sampling contract without L45 semantic guards.

Keeping the prompt identical isolates the effect of post-model acceptance.
The previous, more restrictive L46 prompt is archived as
``live_readable_polish_l46_model_strict_v1.py`` for the failed comparison.
"""

from live_readable_polish_l45_model import PROMPT_VERSION, build_prompt, propose_window

__all__ = ("PROMPT_VERSION", "build_prompt", "propose_window")
