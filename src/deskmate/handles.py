"""Saving the learner's coding profiles, from the Progress page or when they ask Buddy."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from . import profiles
from .config import PLATFORMS, Config, save_profiles


class HandleError(Exception):
    """A username was refused. ``fields`` says why, for each site."""

    def __init__(self, fields: dict[str, str]) -> None:
        super().__init__(" ".join(fields.values()))
        self.fields = fields


def update(config: Config, changes: dict[str, str]) -> dict[str, str]:
    """Save the usernames in ``changes``, where "" takes one away, and return every one saved.

    Each is a username or a link to the profile, and a new one is looked up on its site first.
    A site ``changes`` doesn't name keeps its username.
    """
    handles = {platform: handle for platform, handle in config.profiles.items() if handle}
    refused: dict[str, str] = {}
    for platform in PLATFORMS:
        if platform in changes:
            try:
                handles[platform] = profiles.handle_from(platform, changes[platform])
            except ValueError as exc:
                refused[platform] = str(exc)
    new = [
        platform
        for platform in PLATFORMS
        if platform in changes
        and platform not in refused
        and handles[platform]
        and handles[platform] != config.profiles.get(platform)
    ]
    if new:
        with ThreadPoolExecutor(max_workers=len(new)) as pool:
            answers = pool.map(
                lambda platform: profiles.check_handle(
                    platform, handles[platform], config.profile_cache
                ),
                new,
            )
            refused |= {platform: why for platform, why in zip(new, answers, strict=True) if why}
    if refused:
        raise HandleError(
            {platform: refused[platform] for platform in PLATFORMS if platform in refused}
        )
    saved = {platform: handles[platform] for platform in PLATFORMS if handles.get(platform)}
    save_profiles(config.folder, saved)
    return saved
