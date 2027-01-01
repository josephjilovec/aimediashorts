"""Review media dispatch offline by default; publish only with explicit selection."""

import sys
import logging
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import config
from bot_connectors.base_connector import BaseSocialMediaConnector

logger = logging.getLogger("UnifiedDispatcher")
PLATFORMS = ("twitter", "facebook", "bluesky", "mastodon", "tumblr")


def live_connector(platform):
    # Lazy imports: preview never initializes provider clients or needs their packages.
    if platform == "twitter":
        from bot_connectors.twitter_x import TwitterXConnector
        return TwitterXConnector(dry_run=False)
    if platform == "facebook":
        from bot_connectors.facebook import FacebookConnector
        return FacebookConnector(dry_run=False)
    if platform == "bluesky":
        from bot_connectors.bluesky import BlueskyConnector
        return BlueskyConnector(dry_run=False)
    if platform == "mastodon":
        from bot_connectors.mastodon import MastodonConnector
        return MastodonConnector(dry_run=False)
    if platform == "tumblr":
        from bot_connectors.tumblr import TumblrConnector
        return TumblrConnector(dry_run=False)
    raise ValueError("unsupported platform")


def dispatch_all(dry_run=True, max_per_network=5, platforms=None):
    if platforms is None:
        if not dry_run:
            raise ValueError("live dispatch requires an explicit platform selection")
        platforms = PLATFORMS
    else:
        platforms = tuple(dict.fromkeys(platforms))
    if not platforms or any(platform not in PLATFORMS for platform in platforms):
        raise ValueError("select supported platforms")
    if type(max_per_network) is not int or not 1 <= max_per_network <= 100:
        raise ValueError("max per network must be from 1 to 100")
    # Do not create folders (including a mounted cloud drive), write state,
    # or call any provider in review mode.
    if not dry_run:
        config.ensure_workspace()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    logger.info("Starting media dispatch: %s", "preview only" if dry_run else "explicit live")
    summary = {}
    for platform in platforms:
        try:
            connector = (BaseSocialMediaConnector(platform, dry_run=True) if dry_run
                         else live_connector(platform))
            if not dry_run and connector.dry_run:
                # Missing credentials/dependencies are not successful live dispatch.
                summary[platform] = [{"status": "blocked", "error": "live connector not ready"}]
                continue
            summary[platform] = connector.publish_pending_queue(max_items=max_per_network)
        except Exception:
            # Avoid leaking provider exceptions or private local paths.
            logger.error("Dispatch could not complete for %s; review the queue/ledger", platform)
            summary[platform] = [{"status": "blocked", "error": "dispatch could not complete"}]
    return summary


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Preview only (default)")
    mode.add_argument("--live", action="store_true", help="Actually publish approved media")
    parser.add_argument("--platform", choices=PLATFORMS, action="append",
                        help="Select platform; repeat to select multiple")
    parser.add_argument("--max", type=int, default=5, help="Maximum items per platform")
    args = parser.parse_args(argv)
    if args.live and not args.platform:
        parser.error("--live requires at least one explicit --platform")
    try:
        summary = dispatch_all(dry_run=not args.live, max_per_network=args.max, platforms=args.platform)
    except ValueError as exc:
        parser.error(str(exc))
    return int(any(entry.get("status") in ("blocked", "failed", "error", "uncertain")
                   for entries in summary.values() for entry in entries))


if __name__ == "__main__":
    sys.exit(main())
