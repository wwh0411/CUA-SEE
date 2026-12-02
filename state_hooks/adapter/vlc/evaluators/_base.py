"""Scaffolded helpers for VLC evaluators. No concrete evaluators here."""

from __future__ import annotations

from ...core.state_access import inner_state, meta_get


def playback(state) -> dict:
    return inner_state(state).get("playback", {})

def audio(state) -> dict:
    return inner_state(state).get("audio", {})

def video(state) -> dict:
    return inner_state(state).get("video", {})

def subtitle(state) -> dict:
    return inner_state(state).get("subtitle", {})

def playlist(state) -> dict:
    return inner_state(state).get("playlist", {})

def equalizer(state) -> dict:
    return inner_state(state).get("equalizer", {})

def media_meta(state) -> dict:
    return inner_state(state).get("media_meta", {})

def tracks(state) -> list:
    return inner_state(state).get("tracks", [])

def navigation(state) -> dict:
    return inner_state(state).get("navigation", {})

def stats(state) -> dict:
    return inner_state(state).get("stats", {})

def app(state) -> dict:
    return inner_state(state).get("app", {})
