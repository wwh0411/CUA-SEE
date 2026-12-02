"""Scaffolded helpers for LibreOffice evaluators."""
from __future__ import annotations
from ...core.state_access import inner_state, meta_get


def documents(state) -> list:
    return inner_state(state).get("documents", [])

def active(state) -> dict:
    return inner_state(state).get("active", {})

def app(state) -> dict:
    return inner_state(state).get("app", {})

def active_writer(state) -> dict:
    return active(state).get("writer", {})

def active_calc(state) -> dict:
    return active(state).get("calc", {})

def active_impress(state) -> dict:
    return active(state).get("impress", {})
