"""Valuance comp-analysis agent.

Deterministic valuation engine (search -> score -> adjust -> reconcile)
orchestrated by a Claude tool-use agent that picks the search strategy and
writes the underwriter-facing narrative. All dollar math is plain Python so
every number in a report can be traced to code and config.
"""

__version__ = "0.1.0"
