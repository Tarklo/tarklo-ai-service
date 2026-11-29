"""Standalone agents: one model call each, structured input and output.

Each module defines `Input`, `Output`, `DESCRIPTION` and `build()`. The registry exposes them
as `/v1/agents/<name>` and lets Zuro use them as single-turn sub-agents.
"""
