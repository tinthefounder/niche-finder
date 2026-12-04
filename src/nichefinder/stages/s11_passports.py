"""Passports again after the S11 screen, so each green niche's passport carries its screen verdict and filters.

s6_passports runs before the screen in `nf run all` (the S8 and S10 stages and the score come first), so the full run
renders the passports a second time here. Same code, same outputs as s6_passports.
"""
from __future__ import annotations

from nichefinder.stages.s6_passports import KEYS, NEEDS, run  # noqa: F401

SUMMARY = "Passports again with the S11 screen (second pass of s6_passports)"
