"""Social media connector exports; provider dependencies load only when requested."""

from importlib import import_module

from .base_connector import BaseSocialMediaConnector

_PROVIDERS = {
    "TwitterXConnector": "twitter_x",
    "FacebookConnector": "facebook",
    "BlueskyConnector": "bluesky",
    "MastodonConnector": "mastodon",
    "TumblrConnector": "tumblr",
}

__all__ = ["BaseSocialMediaConnector", *_PROVIDERS]


def __getattr__(name):
    if name in _PROVIDERS:
        value = getattr(import_module("." + _PROVIDERS[name], __name__), name)
        globals()[name] = value
        return value
    raise AttributeError(name)
